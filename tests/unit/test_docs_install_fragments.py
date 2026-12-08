# SPDX-License-Identifier: Apache-2.0
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    'compatibility', Path(__file__).resolve().parents[2] / 'tools/docs_compatibility.py')
compatibility = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compatibility)


def test_install_paths_not_generated_suffixes():
    html = '''<h2 id="livingproof">livingproof</h2>
<h3 id="install">install</h3><a href="#install">top</a>
<h3 id="plugins">plugins</h3><h4 id="install_1">install</h4>
<h3 id="completion">completion</h3><h4 id="install_2">install</h4>
<a href="#install_2">completion</a>'''
    fixed, mapping = compatibility.install_fragments(html)
    assert mapping == {'install': 'livingproof-install', 'install_1': 'install_1',
                       'install_2': 'install'}
    assert '<h3 id="livingproof-install">' in fixed
    assert '<a href="#livingproof-install">top</a>' in fixed
    assert '<a href="#install">completion</a>' in fixed


def test_missing_command_fails_build():
    with pytest.raises(ValueError, match='Missing'):
        compatibility.install_fragments('<h2 id="livingproof">livingproof</h2>')
