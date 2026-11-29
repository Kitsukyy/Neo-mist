"""One local conversation turn in a cancellable, isolated process."""
import argparse
import json
from pathlib import Path
import sys

from mist.bootstrap import create_application
from mist.errors import ErrorCode, MistError
from mist.schemas import ConversationMessage, Role, Sensitivity


def open_app(config, state):
    return create_application(config, state / "audit.jsonl", memory_dir=state / "memory",
                              identity_dir=state / "identity")


def generate(payload, config, state):
    messages = payload["messages"]
    if not isinstance(messages, list) or not messages or messages[-1]["role"] != "user":
        raise ValueError("Envie uma mensagem para iniciar.")
    app = open_app(config, state)
    try:
        history = []
        for item in messages[:-1]:
            if item["role"] not in ("user", "assistant"):
                raise ValueError("Histórico de conversa inválido.")
            history.append(ConversationMessage(role=Role(item["role"]), content=item["text"],
                                               sensitivity=Sensitivity.LOCAL_ONLY))
        app._history = history
        if payload["model"] != "auto":
            app.set_model(payload["model"])
        answer = app.handle(messages[-1]["text"], Sensitivity.LOCAL_ONLY)
        return {"text": answer.text, "simulated": answer.simulated, "model": answer.model}
    finally:
        app.close()


def memory_operation(payload, config, state):
    """Read or correct one owner-authorized NEMOS record for the active project."""
    operation = payload.get("operation")
    project = payload.get("project")
    app = open_app(config, state)
    try:
        if project is not None:
            if not isinstance(project, str) or len(project) > 128:
                raise ValueError("Projeto inválido.")
            app.use_project(project)
        from mist import memory_controls
        if operation == "list":
            offset = payload.get("offset", 0)
            return {"status": memory_controls.status(app), "offset": offset,
                    **memory_controls.listing(app, limit=200, offset=offset)}
        if operation == "inspect":
            return memory_controls.inspect(app, payload.get("id"))
        if operation == "correct":
            return memory_controls.mutate(app, payload.get("id"), payload.get("revision"), "correct",
                                          text=payload.get("text"))
        raise ValueError("Operação de memória inválida.")
    finally:
        app.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    try:
        payload = json.load(sys.stdin)
        if payload.get("kind") == "memory":
            result = memory_operation(payload, args.config_dir, args.state)
        else:
            result = generate(payload, args.config_dir, args.state)
    except MistError as exc:
        conflict = getattr(exc, "code", None) == ErrorCode.TOOL_CONFLICT
        result = {"error": "Esta memória mudou desde a consulta. Recarregue a revisão atual antes de tentar novamente."
                  if conflict else str(exc), "code": "revision_conflict" if conflict else "motor_error"}
    except Exception:
        result = {"error": "O motor local não conseguiu concluir a resposta."}
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
