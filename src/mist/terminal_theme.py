"""Mist Atmosphere terminal tokens, capability and accessibility preferences."""
from dataclasses import dataclass
import os

@dataclass(frozen=True)
class AtmosphereTokens:
    background: str = '#101820'
    foreground: str = '#d5e1e9'
    muted: str = '#9eb3c2'
    accent: str = '#a5cfee'
    border: str = '#526a7c'
    success: str = '#acd1bd'
    warning: str = '#dcc995'
    error: str = '#e8b4ac'

TOKENS = AtmosphereTokens()
THEMES = ('atmosphere', 'contrast', 'terminal')

def theme_css(theme='atmosphere', density='comfortable'):
    if theme not in THEMES or density not in ('comfortable','compact'): raise ValueError('Tema ou densidade inválida')
    t = TOKENS
    bg = 'ansi_default' if theme=='terminal' else t.background if theme=='atmosphere' else '#000000'
    fg = t.foreground if theme!='contrast' else '#ffffff'
    muted = t.muted if theme!='contrast' else '#d5e1e9'
    css = f'''Screen {{ background: {bg}; color: {fg}; }}
    #brand, .label {{ color: {t.accent}; }}
    #status, .notice, CollapsibleTitle, Footer {{ color: {muted}; }}
    #composer {{ background: {bg}; color: {fg}; border-top: solid {t.border}; }}
    #composer .text-area--cursor-line {{ background: {bg}; }}
    Collapsible, CollapsibleTitle, .activity-pane, .activity-details-button,
    Footer, FooterKey, FooterKey .footer-key--key, FooterKey .footer-key--description {{ background: {bg}; }}
    CollapsibleTitle:hover {{ background: {bg}; }}
    #context {{ background: {bg}; }}
    #conversation, #context {{ scrollbar-background: {bg}; scrollbar-background-hover: {bg}; scrollbar-background-active: {bg}; }}
    #composer:focus {{ border-top: solid {t.accent}; }}
    .tool-completed CollapsibleTitle {{ color: {t.success}; }}
    .tool-failed CollapsibleTitle {{ color: {t.error}; }}
    .tool-partial CollapsibleTitle {{ color: {t.warning}; }}
    .narrow #conversation {{ padding: 0 1; }}
    .narrow #composer {{ margin: 0 1; }}
    .short #brand {{ height: 1; }}
    .short #composer {{ height: 2; }}
    .short Footer {{ display: none; }}
    .plain #composer, .plain #composer:focus {{ border-top: ascii {t.border}; }}
    .plain .user {{ border-left: ascii {t.border}; }}
    .plain #context {{ border-left: ascii {t.border}; }}
    '''
    if density=='compact':css+='\n.user { margin-top: 0; } .notice { margin: 0; } #brand { height: 1; }'
    return css

@dataclass(frozen=True)
class TerminalPreferences:
    theme: str = 'atmosphere'
    density: str = 'comfortable'
    reduced_motion: bool = True
    ascii: bool = False

    @classmethod
    def from_environment(cls):
        plain = 'NO_COLOR' in os.environ or os.environ.get('TERM')=='dumb'
        return cls(theme='terminal' if plain else os.environ.get('MIST_THEME','atmosphere'),
                   density=os.environ.get('MIST_DENSITY','comfortable'),
                   reduced_motion=os.environ.get('MIST_REDUCED_MOTION','1')!='0',
                   ascii=os.environ.get('TERM')=='dumb')
