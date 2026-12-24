# Whole Home Audio — Agent Guide

Home Assistant **Marketplace** custom integration (`custom_components/whole_home_audio/` + root `hacs.json`; HACS was absorbed into HA Core in 2026.11, and `hacs.json` is still required).

## Conventions & invariants

- **Keep core logic HA-free:** `custom_components/whole_home_audio/coordinator.py` and `mixer.py` must not import `homeassistant`. Use the injected `HaAdapter` protocol so unit tests run fast without HA Core (`tests/test_whole_home_audio.py` loads those modules via a stub package to skip `__init__.py`).
- **Rename-friendly metadata:** keep `DOMAIN` and `INTEGRATION_NAME` centralized in `const.py` with no hardcoded domain strings in logic. Renaming touches: folder `custom_components/<domain>/`, `manifest.json`, `const.py`, `hacs.json`, `strings.json` / `translations/en.json`, and `services.yaml`.
- **HA 2026.11+ patterns:** use `entry.runtime_data` (not `hass.data`), modern `OptionsFlow` (no manual `__init__` assigning `self.config_entry`), `_attr_name = None` on the primary `media_player` entity (with `_attr_has_entity_name = True`), and keep `strings.json` identical to `translations/en.json`.
- **Verification limits:** HA Core is not installed locally, so `__init__.py`, `config_flow.py`, `media_player.py`, `switch.py`, and `button.py` are syntax-checked only (`py_compile`), not runtime-tested against HA.
- **Pre-publish placeholders:** `manifest.json` still has placeholder `OWNER` URLs and empty `codeowners`, and `custom_components/whole_home_audio/brand/icon.png` does not exist yet.

## Verification commands

```bash
python3 -m venv .venv
uv pip install --python .venv/bin/python pytest pytest-asyncio pyyaml
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m py_compile custom_components/whole_home_audio/*.py
```
