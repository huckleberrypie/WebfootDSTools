# Webfoot DS tools

Tools for the files of *Kit Mystery Challenge!* (Nintendo DS, 2008): an add-on for Blender, a viewer for models, converters for textures, and an unpacker for the game's archive. They were made for [Kit Mystery Challenge: Demystified](https://github.com/huckleberrypie/KitMysteryChallengeDemystified), the fan-made port. You need your own copy of the game. No file of it is in here.

| Task | Tool |
|---|---|
| Import, change and export models in Blender 5.1 or later | The Webfoot DS add-on, see [INSTALL_BLENDER_ADDON.md](INSTALL_BLENDER_ADDON.md) |
| Look at a model in the browser | `view_webfoot.py` |
| Check models, or print what is in them | `parse_webfoot_model.py` |
| Turn textures into PNG files | `dstex_to_png.py` |
| Turn PNG files into textures | `png_to_dstex.py` |
| Unpack `FileSystem.pak` | `unpack_filesystem_pak.py` |
| List the unpacked files with their checksums | `gen_manifest.py` |
| List all models of the game | `gen_model_list.py` |
| Correct the numbers in decompiled Lua scripts | `build_lua_source_tree.py` |

The two converters need Pillow and numpy (`python -m pip install pillow numpy`), the others only Python 3. How to use a tool is in its first lines, or shown with `--help`.

The port has two programs that do some of this without Python: `kit-extract` unpacks the ROM or the archive, and `kit-dstex` converts textures.

## Quick start

```bash
python unpack_filesystem_pak.py FileSystem.pak unpacked -l namelists/american_girl_kit_mystery_challenge.txt
python view_webfoot.py unpacked/areas/attic/attic.dss --unpacked unpacked
python build_blender_addon.py
```

The last line writes the add-on for Blender to `output`.

The file formats are described in the folder `docs` of the port: `model-format.md` for models and textures, `filesystem-pak.md` for the archive, `lua-scripts.md` for the scripts.

## Lists

The archive has no file names, only their checksums. These lists show which names were found, and how.

| File | Contents |
|---|---|
| `namelists/american_girl_kit_mystery_challenge.txt` | The names of all 2,029 files, for `unpack_filesystem_pak.py` |
| `recovered_names.csv` | The last 98 names, with the evidence for each |
| `unnamed_crc_paths.csv` | Names that were found through their checksums |
| `webfoot_common_names.txt`, `webfoot_extended_names.txt` | The names that were known first |
| `model_list.csv` | The models: with or without a skeleton, number of nodes |

## The models of the sample mods

`samples/detective_kit.py` and `samples/meme_plaza.py` made the models and textures of two sample mods. To run them, put the repository of the samples beside this one, under the name `mods`:

```bash
blender --background --python samples/detective_kit.py
```

This overwrites the Blender file and the models in that package.

## Licence

GNU GPL v3 or later, see [LICENSE](LICENSE). It applies to the tools, not to what you make with them: your models and textures are yours.

`unpack_filesystem_pak.py` and `webfoot/compression.py` are by irdkwia. They come unchanged from [webfoot-ds-pak](https://github.com/irdkwia/webfoot-ds-pak), where the first one is called `extract_pak.py`, and are under the GNU GPL v3.

This is a fan-made project and is in no way affiliated or associated with the original owners. Like the port, it was made with AI coding assistance; what its maintainer says about that is in the README of the port.
