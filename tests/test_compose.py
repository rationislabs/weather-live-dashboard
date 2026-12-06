from pathlib import Path

COMPOSE = (Path(__file__).resolve().parents[1] / "compose.yml").read_text()


def test_host_port_can_be_changed():
    # another app on the host may hold 8080: HOST_PORT=8085 docker compose up
    assert '"127.0.0.1:${HOST_PORT:-8080}:8080"' in COMPOSE


def test_compose_passes_every_setting_the_readme_lists():
    # CACHE_TTL=60 docker compose up did nothing: only DEFAULT_CITY reached the container.
    import re

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
    listed = set(re.findall(r"^\| `([A-Z_]+)` \|", readme, re.M)) - {"HOST", "PORT"}
    assert listed and all(f"{v}: ${{{v}:-" in COMPOSE for v in listed), listed
