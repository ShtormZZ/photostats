@echo off
rem Compatibility entry point for existing shortcuts.
call "%~dp0PhotoArchiveMax.bat" %*
exit /b %errorlevel%
