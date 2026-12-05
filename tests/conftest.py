import json
from pathlib import Path
import random
import string

import pytest

from jips import audioserver as audioserver_module
from jips.audioserver import audioserver, load_dicts

from .fakedicts import build_fake_dicts

test_data_path = (Path(__file__).parent / "test-data").resolve()

REAL_DICT_NAMES = ("nhk16", "shinmeikai8", "daijisen")

real_dicts_present = all(
    (audioserver_module.dict_dir / f"{name}.zip").exists()
    for name in REAL_DICT_NAMES
)

requires_real_dicts = pytest.mark.skipif(
    not real_dicts_present,
    reason="real dictionary ZIPs not present in dicts/ (they are not in git)",
)


def random_string(prefix: str = "", n: int = 32) -> str:
    return prefix + "".join(random.choice(string.ascii_lowercase) for _ in range(n))


@pytest.fixture(scope="session")
def fake_dicts(tmp_path_factory):
    """DictClients loaded from tiny fake dictionaries (see fakedicts.py)."""
    loaded = load_dicts(build_fake_dicts(tmp_path_factory.mktemp("dicts")))
    yield loaded
    for client in loaded.values():
        client.close()


@pytest.fixture(scope="session", autouse=True)
def close_real_dicts():
    yield
    for client in audioserver_module.dicts.values():
        client.close()


@pytest.fixture
def app(request, monkeypatch):
    """The Flask app serving the fake dictionaries.

    Tests marked ``real_dicts`` get the dictionaries in dicts/ instead.
    """
    audioserver.config["TESTING"] = True
    audioserver.config["DEBUG"] = False
    if request.node.get_closest_marker("real_dicts") is None:
        fake = request.getfixturevalue("fake_dicts")
        monkeypatch.setattr(audioserver_module, "dicts", fake)
    return audioserver


@pytest.fixture(scope="session")
def audiojson_schema():
    """Yomitan's custom-audio-list schema (vendored from upstream Yomitan:
    ext/data/schemas/custom-audio-list-schema.json)."""
    with open(test_data_path / "yomitan-custom-audio-list-schema.json") as schema_f:
        return json.load(schema_f)
