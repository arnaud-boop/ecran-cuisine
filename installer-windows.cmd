@echo off
rem Installe Tavla sous Windows (D-045) : environnement Python dans local\python-tavla et
rem raccourci "Tavla" dans le menu Démarrer. Double-clic dans l'Explorateur de fichiers.
rem Option : installer-windows.cmd --demarrage (Tavla s'ouvre à l'ouverture de session).
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python 3.13 est introuvable. Il s'installe depuis python.org, avec le lanceur "py".
  if not defined CI pause
  exit /b 1
)
py -3.13 installer_windows.py %*
set CODE=%errorlevel%
if not defined CI pause
exit /b %CODE%
