@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul

title APK Create

cd /d "%~dp0"

echo.
echo ========================================
echo  APK Create
echo ========================================
echo.

where flutter >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Flutter not found. Add Flutter to PATH.
  pause
  exit /b 1
)

set "PY="
where python >nul 2>&1 && set "PY=python"
if not defined PY (
  where python3 >nul 2>&1 && set "PY=python3"
)
if not defined PY (
  echo [ERROR] Python not found.
  pause
  exit /b 1
)

echo Enter app name for THIS build.
echo - Type a name  = new separate app (own icon label + applicationId)
echo - Press Enter  = keep current settings as-is
echo.
set /p "USER_LABEL=Name: "

if not "!USER_LABEL!"=="" (
  if exist "%~dp0set_app_name.py" (
    "%PY%" "%~dp0set_app_name.py" "!USER_LABEL!"
    if errorlevel 1 (
      echo [ERROR] Name / applicationId update failed.
      pause
      exit /b 1
    )
  ) else (
    echo [ERROR] set_app_name.py not found.
    pause
    exit /b 1
  )
) else (
  echo Keep current settings. No change.
)

echo.
echo [1/3] flutter pub get
call flutter pub get
if errorlevel 1 (
  echo [ERROR] flutter pub get failed.
  pause
  exit /b 1
)

echo.
echo [2/3] flutter build apk --release
call flutter build apk --release
if errorlevel 1 (
  echo [ERROR] APK build failed.
  pause
  exit /b 1
)

set "APK_PATH=%CD%\build\app\outputs\flutter-apk\app-release.apk"
echo.
echo [3/3] Done
if exist "%APK_PATH%" (
  echo APK: %APK_PATH%
  echo.
  set /p "OPEN_FOLDER=Open folder? Y/N: "
  if /i "!OPEN_FOLDER!"=="Y" explorer /select,"%APK_PATH%"
) else (
  echo [WARN] APK not found: %APK_PATH%
)

echo.
pause
endlocal
