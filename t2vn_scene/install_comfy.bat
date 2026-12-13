@echo off
chcp 65001 >nul
rem 把動態場景的 ComfyUI 節點與 workflow 裝進 ComfyUI：
rem   1) 節點：用「連結」放進 custom_nodes\t2vn_scene（不複製，改這裡就等於改那裡）
rem   2) workflow：把 ..\workflows\scene_*.json 複製到 ComfyUI\user\default\workflows
rem 用法：install_comfy.bat [ComfyUI 資料夾]   預設 I:\ComfyUI
set "COMFY=%~1"
if "%COMFY%"=="" set "COMFY=I:\ComfyUI"
set "SRC=%~dp0"
if "%SRC:~-1%"=="\" set "SRC=%SRC:~0,-1%"
if not exist "%COMFY%\custom_nodes" (echo 找不到 %COMFY%\custom_nodes & exit /b 1)
if exist "%COMFY%\custom_nodes\t2vn_scene" (
  echo 節點已存在：%COMFY%\custom_nodes\t2vn_scene
) else (
  mklink /J "%COMFY%\custom_nodes\t2vn_scene" "%SRC%"
  if errorlevel 1 (echo 連結失敗，可改成手動複製整個 t2vn_scene 資料夾 & exit /b 1)
)
if exist "%COMFY%\user\default\workflows" (
  copy /Y "%SRC%\..\workflows\scene_*.json" "%COMFY%\user\default\workflows\" >nul
  echo 已複製 workflow：scene_1_character / scene_2_background / scene_3_effects / scene_all_in_one
) else (
  echo 找不到 %COMFY%\user\default\workflows，請手動複製 workflows\scene_*.json
)
echo 完成。重開 ComfyUI 後，節點在 t2vn/scene 分類。
