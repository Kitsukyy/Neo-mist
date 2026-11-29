"""Generation accounting; embedding tokenizers are never used here."""
from pathlib import Path
import subprocess
from functools import lru_cache

@lru_cache(maxsize=2)
def _tokenizer(path,mtime,size):
    from tokenizers import Tokenizer
    return Tokenizer.from_file(path)

from nemos.contracts import NemosError
from mist.errors import ErrorCode, MistError

class GenerationCounter:
    def __init__(self,model):
        self.model=model;self._tokenizer=None;self.method='utf8_conservative_estimate'
        if model.tokenizer_directory and not model.external:
            try:
                from mist.embeddings import require_hd
                path=require_hd(Path(model.tokenizer_directory)/'tokenizer.json')
                info=path.stat()
                self._tokenizer=_tokenizer(str(path),info.st_mtime_ns,info.st_size);self.method='generation_tokenizer_with_template_reserve'
            except (ImportError,OSError,ValueError,RuntimeError,NemosError,subprocess.SubprocessError):pass
    def count(self,text):
        if self._tokenizer is None:return len(text.encode('utf-8'))
        return len(self._tokenizer.encode(text,add_special_tokens=False).ids)
    def messages(self,messages,output_contract=None,*,native_tools=()):
        # Reserve chat framing separately. This is not the runtime's exact chat
        # template, so diagnostics never call the result an exact prompt count.
        return (256+sum(64+self.count(m.content) for m in messages)
                +(self.count(output_contract.model_dump_json())+128 if output_contract else 0)
                +sum(self.count(tool.model_dump_json())+128 for tool in native_tools))
    def fits(self,messages,reserve,output_contract=None,*,native_tools=()):
        return self.messages(messages,output_contract,native_tools=native_tools)+reserve<=self.model.context_tokens
    def require(self,messages,reserve,output_contract=None,*,native_tools=()):
        if not self.fits(messages,reserve,output_contract,native_tools=native_tools):raise MistError(ErrorCode.INVALID_INPUT)
