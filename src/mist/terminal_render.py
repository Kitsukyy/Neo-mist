"""Safe native Rich rendering used only by rich terminal frontends."""
import json
from rich.syntax import Syntax
from rich.text import Text
from mist.files import terminal_text

def inspection(content):
    text=terminal_text(content)
    if text.startswith(('diff --git ', '--- ', '@@ ')):
        return Syntax(text,'diff',theme='nord',word_wrap=True,background_color='default')
    try:data=json.loads(text)
    except (ValueError,TypeError):return Text(text)
    return Syntax(json.dumps(data,ensure_ascii=False,indent=2),'json',theme='nord',word_wrap=True,background_color='default')

def diff(content):
    return Syntax(terminal_text(content),'diff',theme='nord',word_wrap=True,background_color='default')
