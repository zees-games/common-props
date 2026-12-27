Shared prop, texture and sound assets for the games, and the pack generator. This repository and its packs are public.

- Licence gate: CC0, own work, or CC-BY with credit, recorded in `catalogue.tsv` and `licence.json`. Never Valve or another game's files. If the licence cannot be established, list it in `excluded.tsv` instead.
- Before committing run the valve-file check: `python3 <gs-cloud>/tools/check_valve_files.py` against this checkout.
- No `class_name` or `uid://` in anything that goes into a pack.
- Use `tools/packs.py`; slicing and licence code lives in gs-map-convert, do not copy it here.
- Every file stays under 100 MB (no LFS). Push in batches under 2 GB.
