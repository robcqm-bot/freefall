@echo off
rem freefall-cli.cmd on PATH: run the bundled brain's command line. For
rem example: freefall-cli.cmd deepseek-account login
"%~dp0..\brain\python\python.exe" -I -B -m freefall.cli %*
