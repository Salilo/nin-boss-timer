@echo off
rem Roda o programa a partir do código (precisa do Python 3.12 e das dependências de requirements.txt)
cd /d "%~dp0"
python -m bosstimer.app %*
