@echo off
rem Gera dist\NinHubOverlay\NinHubOverlay.exe (PyInstaller, sem OpenCV: a detecção por sprite é opcional e fica fora do executável)
cd /d "%~dp0"
.venv\Scripts\python -m PyInstaller --noconfirm --clean --onedir --noconsole --name NinHubOverlay ^
  --add-data "data\bosses.json;data" --add-data "data\maps.json;data" --add-data "data\icons;data\icons" --add-data "data\drops.json;data" --add-data "data\items.json;data" --add-data "data\item_icons;data\item_icons" --add-data "data\mob_icons;data\mob_icons" ^
  --hidden-import pystray._win32 --hidden-import winsdk.windows.media.ocr --hidden-import winsdk.windows.globalization ^
  --hidden-import winsdk.windows.graphics.imaging --hidden-import winsdk.windows.storage.streams ^
  --exclude-module cv2 --exclude-module matplotlib --exclude-module scipy --exclude-module pandas ^
  bosstimer_main.py
