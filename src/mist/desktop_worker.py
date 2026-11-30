"""One local conversation turn in a cancellable, isolated process."""
import argparse
import json
from pathlib import Path
import sys

from mist.bootstrap import create_application
from mist.errors import ErrorCode, MistError
from mist.schemas import ConversationMessage, Role, Sensitivity


def open_app(config, state, allow_external=False):
    return create_application(config, state / "audit.jsonl", memory_dir=state / "memory",
                              identity_dir=state / "identity", allow_external=allow_external)


def select_project(app, value):
    if value is None:
        app.set_project(None)
        return None
    if isinstance(value, dict):
        project = value.get("id")
        name = value.get("name")
        objective = value.get("description", "")
    else:
        project, name, objective = value, None, ""
    if not isinstance(project, str):
        raise ValueError("Projeto inválido.")
    catalog = app.require_projects()
    try:
        catalog.get(project, active=True)
    except MistError as exc:
        if exc.code is not ErrorCode.PROJECT_NOT_FOUND or not name:
            raise
        catalog.create(project, name, objective, app._source())
    app.use_project(project)
    return project


def generate(payload, config, state, allow_external=False):
    app = open_app(config, state, allow_external)
    try:
        if "conversation_id" in payload:
            return generate_session(payload, app, allow_external)
        messages = payload["messages"]
        if not isinstance(messages, list) or not messages or messages[-1]["role"] != "user":
            raise ValueError("Envie uma mensagem para iniciar.")
        history = []
        for item in messages[:-1]:
            if item["role"] not in ("user", "assistant"):
                raise ValueError("Histórico de conversa inválido.")
            history.append(ConversationMessage(role=Role(item["role"]), content=item["text"],
                                               sensitivity=Sensitivity.EXTERNAL_ALLOWED if allow_external else Sensitivity.LOCAL_ONLY))
        app._history = history
        if payload["model"] != "auto":
            app.set_model(payload["model"])
        answer = app.handle(messages[-1]["text"], Sensitivity.EXTERNAL_ALLOWED if allow_external else Sensitivity.LOCAL_ONLY)
        return {"text": answer.text, "simulated": answer.simulated, "model": answer.model}
    finally:
        app.close()


def generate_session(payload, app, allow_external=False):
    from uuid import UUID
    from mist.sessions import SessionStore

    conversation_id = str(UUID(str(payload["conversation_id"])))
    app.session_id = UUID(conversation_id)
    project = select_project(app, payload.get("project"))
    session_store = SessionStore(app.require_memory(), owner=app.relationship.owner)
    metadata = session_store.metadata(conversation_id)
    if metadata is None:
        session_store.save(app, str(payload.get("title") or "Nova conversa")[:100])
    else:
        if metadata["project"] != project:
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        session_store.resume(app, conversation_id)
    model = payload.get("model", "auto")
    app.set_model(model)
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > app.settings.max_input_chars:
        raise MistError(ErrorCode.INVALID_INPUT)
    answer = app.handle(text, Sensitivity.EXTERNAL_ALLOWED if allow_external else Sensitivity.LOCAL_ONLY)
    session_store.save(app, str(payload.get("title") or text[:100])[:100])
    return {"text": answer.text, "simulated": answer.simulated, "model": answer.model,
            "conversation_id": conversation_id, "project": app.project,
            "profile": str(app.relationship.owner)}


def memory_operation(payload, config, state, allow_external=False):
    """Read or correct one owner-authorized NEMOS record for the active project."""
    operation = payload.get("operation")
    project = payload.get("project")
    app = open_app(config, state, allow_external)
    try:
        if project is not None:
            select_project(app, project)
        from mist import memory_controls
        if operation == "list":
            offset = payload.get("offset", 0)
            return {"status": memory_controls.status(app), "offset": offset,
                    **memory_controls.listing(app, limit=200, offset=offset)}
        if operation == "search":
            offset = payload.get("offset", 0)
            return {"status": memory_controls.status(app), "offset": offset,
                    **memory_controls.listing(app, limit=200, offset=offset,
                                              query=payload.get("query"))}
        if operation == "inspect":
            return memory_controls.inspect(app, payload.get("id"))
        if operation == "correct":
            return memory_controls.mutate(app, payload.get("id"), payload.get("revision"), "correct",
                                          text=payload.get("text"))
        raise ValueError("Operação de memória inválida.")
    finally:
        app.close()


def project_summary(item):
    return {"key": item.key, "name": item.name, "objective": item.objective,
            "state": item.state.value, "revision": item.revision}


def project_operation(payload, config, state, allow_external=False):
    """Expose the motor's canonical project catalog to the desktop adapter."""
    app = open_app(config, state, allow_external)
    try:
        store = app.require_projects()
        operation = payload.get("operation")
        if operation == "list":
            return {"items": [project_summary(item) for item in store.list()],
                    "active_project": app.project}
        if operation in ("get", "open"):
            item = store.get(payload.get("key"), active=operation == "open")
            if operation == "open":
                app.use_project(item.key)
            return project_summary(item)
        if operation == "create":
            item = store.create(payload.get("key"), payload.get("name"),
                                payload.get("objective", ""), app._source())
            return project_summary(item)
        raise ValueError("Operação de projeto inválida.")
    finally:
        app.close()


def error_result(error):
    code = getattr(error, "code", None)
    messages = {
        ErrorCode.TOOL_CONFLICT: ("revision_conflict", "Esta memória mudou desde a consulta. Recarregue a revisão atual antes de tentar novamente."),
        ErrorCode.PROVIDER_UNAVAILABLE: ("provider_unavailable", "O provedor local está indisponível. Confira se o modelo continua ativo e tente novamente."),
        ErrorCode.PROVIDER_TIMEOUT: ("provider_timeout", "O provedor local demorou demais para responder. Você pode tentar novamente."),
        ErrorCode.PROVIDER_AUTH: ("provider_auth", "O provedor recusou a autenticação configurada."),
        ErrorCode.RATE_LIMIT: ("provider_rate_limit", "O provedor limitou as solicitações. Aguarde e tente novamente."),
        ErrorCode.UNKNOWN_MODEL: ("unknown_model", "O modelo selecionado não está disponível nesta configuração."),
        ErrorCode.MEMORY_UNAVAILABLE: ("memory_unavailable", "O armazenamento local da Mist está indisponível."),
        ErrorCode.AUTHORIZATION_DENIED: ("authorization_denied", "Esta conversa ou memória não pertence ao perfil e projeto selecionados."),
        ErrorCode.PROJECT_NOT_FOUND: ("project_not_found", "O projeto selecionado não está disponível no motor local."),
    }
    result = messages.get(code)
    if result:
        return {"error": result[1], "code": result[0]}
    return {"error": "O motor local não conseguiu concluir a operação.", "code": "engine_error"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--allow-external", action="store_true")
    args = parser.parse_args()
    try:
        payload = json.load(sys.stdin)
        if payload.get("kind") == "memory":
            result = memory_operation(payload, args.config_dir, args.state, args.allow_external)
        elif payload.get("kind") == "project":
            result = project_operation(payload, args.config_dir, args.state, args.allow_external)
        else:
            result = generate(payload, args.config_dir, args.state, args.allow_external)
    except MistError as exc:
        result = error_result(exc)
    except Exception:
        result = {"error": "O motor local não conseguiu concluir a resposta."}
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
