"""Verify the standalone build, HTML references and preservation of visual assets."""
from collections import Counter
import base64
import hashlib
from html.parser import HTMLParser
import importlib.util
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('mist_build', PROJECT / 'scripts/build.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
html = build.OUTPUT.read_text()
assert html == build.assemble(), 'Distribution differs from sources'
assert 'assets/runtime/' not in html, 'An image was not incorporated into the distribution'
assert 'src="./scripts/' not in html and 'href="./styles/' not in html

class Structure(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.refs = []
        self.scripts = 0
        self.styles = 0
    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if data.get('id'):
            self.ids.append(data['id'])
        if tag == 'use' and data.get('href', '').startswith('#'):
            self.refs.append(data['href'][1:])
        self.scripts += tag == 'script'
        self.styles += tag == 'style'

parsed = Structure()
parsed.feed(html)
assert len(parsed.ids) == len(set(parsed.ids)), 'Duplicate HTML ID'
assert not set(parsed.refs) - set(parsed.ids), 'Missing SVG symbols'
assert parsed.scripts == 3 and parsed.styles == 2
records = json.loads((PROJECT / 'assets/runtime/manifest.json').read_text())
for record in records:
    path = PROJECT / record['file']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == record['sha256']
    if path.suffix == '.svg':
        ET.parse(path)
# Fingerprint of the sorted image hashes (including duplicates) verified against V1.
baseline_digest = '3ae8c2db55f7c79b135ffe7b8dae7ff85adddfee4588d9d36bcdd11c019361af'
image_hashes = sorted(record['sha256'] for record in records)
assert hashlib.sha256('\n'.join(image_hashes).encode()).hexdigest() == baseline_digest, 'Visual assets differ from V1'
embedded = re.findall(r'data:image/[A-Za-z0-9.+-]+;base64,([A-Za-z0-9+/=]+)', html)
assert Counter(hashlib.sha256(base64.b64decode(value)).hexdigest() for value in embedded) == Counter(record['sha256'] for record in records)
source_size = sum(path.stat().st_size for path in (PROJECT / 'src').rglob('*') if path.is_file())
previous_size = 5_419_780  # Size of the archived V1 sources in bytes.
assert source_size < previous_size / 2
print(f'PASS build: {parsed.scripts} scripts, {parsed.styles} styles, unique IDs, all SVG references, {len(records)} visual resources preserved.')
print(f'Editable sources: {previous_size:,} → {source_size:,} bytes ({(1-source_size/previous_size)*100:.1f}% smaller).')
