# ABVME
**Asset Bundles Viewer Modifier and Exporter**

A simple tool for viewing, modifying, and exporting Unity Asset Bundles.
Easy to use like [AssetStudio](https://github.com/Perfare/AssetStudio), but focused on making asset modification simpler. Built with Python using [UnityPy](https://github.com/K0lb3/UnityPy).

## 📸 Screenshot

<details>
  <summary><b>Click to expand</b></summary>
  <img src="assets/image.png" width="100%">
</details>

## Usage
- Pre-built Windows builds from [Releases](https://github.com/com55/ABVME/releases/latest):
  - **Setup** (`ABVME-Windows-x64-Setup.exe`) — per-user install under Local AppData; Start Menu; optional `.bundle` / `.unity3d` file association; can update from **About**
  - **Portable** (`ABVME-Windows-x64-Portable.zip`) — unzip and run; updates via the Releases page
- Linux: portable zip from [Releases](https://github.com/com55/ABVME/releases/latest)
- Or clone and run from source:
  ```bash
  git clone https://github.com/com55/ABVME.git
  cd ABVME
  ```
  - **Using [uv](https://github.com/astral-sh/uv#installation) (Recommended)**
    ```bash
    uv sync
    uv run main.py
    ```
  - **Using pip**
    ```bash
    pip install -r requirements.txt
    python main.py
    ```

## Features
- **Asset Preview** - View images, text, audio, and 3D meshes (lazy Dump tab; copy image from preview)
- **Asset Export** - Export single or multiple selected assets, including Sprite PNG, Mesh OBJ, and AudioClip
- **Revert Changes** - Restore the selected asset to its original contents. Opening a new set of bundles or closing ABVME prompts if any changes still need saving
- **Asset Replacement** - Confirm before every replace (button / menu / drag-drop)
  - **Texture2D** — optional Texture Replace Options (format, mipmaps, filter/wrap, and more); short confirm with **Options…**, or always show the full dialog
  - **TextAsset** — accepts any non-bundle file; if the suffix is not in that object's container, a confirm dialog appears
- **Bundle Saving** - Save modified AssetBundles back to disk (all / selected / per-bundle)
- **Save / Options** - Compression (including LZ4HC), resource patch method (Inline / Orphan cleanup / Rebuild .resS), and CRC correction (Off / On / Auto for Windows); Save dialog can collapse options and list only changed files
- **Table** - Size column; empty name/container/source shown as dim `(none)`; replaced rows highlighted green; filter by Type and Source File
- **Menus** - File / Asset / Options / About; **Display all assets**; in-app **Check for Updates** from About
- **Open Folder** - Load top-level UnityFS bundles from a folder, including `.bundle`, `.unity3d`, and `.ab` (`Ctrl+Shift+O`); confirms before loading 100+ files
- **Open Recent** - Reopen one of the last ten sets of files from the File menu
- **Drag & Drop**
  - Drop files anywhere on the window (table, preview, and empty space all count)
  - AssetBundles open directly in an empty workspace. With files already open, choose **Add to Open Files**, **Open New Set**, or **Cancel**
  - Other files replace the selected asset
- **Open from Explorer** - Selecting multiple bundle files and opening them loads everything into one window (launches within ~500ms are merged)
- **Shortcuts** - `Ctrl+O`, `Ctrl+Shift+O`, `Ctrl+Shift+S`, `Ctrl+R`, `Ctrl+E`, `Ctrl+Q`
- **Supported asset types**
  - **TextAsset** — view, export, replace
  - **Texture2D** — view, export, replace
  - **Sprite** — view and export PNG
  - **SpriteAtlas** — view the packed texture
  - **AudioClip** — play and export WAV or the original Ogg/M4A
  - **Mesh** — rotate, pan, zoom, show wireframe, and export OBJ

## TODO
- [x] Mesh preview and OBJ export
- [x] CRC Corrector - Make CRC32 the same as the original file after modification
- [ ] Bundles Migration - Transfer modifications to new base files
- [ ] Atlas Image Unpacker
- [ ] [SpineSkeletonDataConverter](https://github.com/wang606/SpineSkeletonDataConverter) integration (add-on)
- [ ] [SpineViewer](https://github.com/ww-rm/SpineViewer) to render preview file integration (add-on)
- [ ] [BA-AD](https://github.com/Deathemonic/BA-AD) integration to find and download files when migrating to other platforms where they were not downloaded (add-on)

## Contributing
- Found a bug or have a suggestion? Please [open an issue](https://github.com/com55/ABVME/issues)
- Pull requests are welcome!

## Acknowledgments
- [vgmstream](https://github.com/vgmstream/vgmstream) - FSB Vorbis setup data ([ISC notice](assets/audio/NOTICE))
- [AssetStudio](https://github.com/Perfare/AssetStudio) - The main inspiration
- [UnityPy](https://github.com/K0lb3/UnityPy) - Core library
- [PhotoViewer](https://stackoverflow.com/questions/35508711/how-to-enable-pan-and-zoom-in-a-qgraphicsview/35514531#35514531) - PhotoViewer implementation reference 

## License
MIT
