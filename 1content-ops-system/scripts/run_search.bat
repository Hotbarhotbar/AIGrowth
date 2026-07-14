@echo off
REM ── System A 搜索定时任务运行器 ──
REM 用法:
REM   run_search.bat morning    (早班，建议 8:30)
REM   run_search.bat evening    (晚班，建议 21:00)
REM
REM 部署说明:
REM   【Windows 任务计划程序】
REM     新建任务 → 触发器(每日 8:30 / 21:00) → 操作:
REM       cmd /c D:\click\molikeji\agent\1content-ops-system\scripts\run_search.bat morning
REM     （晚班把 morning 改成 evening）
REM
REM   【Linux 服务器 cron】 在 crontab -e 中加入（搜索+DeepSeek生成一步到位）:
REM     30 8 * * * cd /opt/content-ops-system && /opt/venv/bin/python scripts/run_pipeline.py morning >> data/search_cron.log 2>&1
REM     0 21 * * * cd /opt/content-ops-system && /opt/venv/bin/python scripts/run_pipeline.py evening >> data/search_cron.log 2>&1

set PYTHON=C:\Users\86188\.workbuddy\binaries\python\envs\content_ops\Scripts\python.exe
set ROOT=D:\click\molikeji\agent\1content-ops-system
set SHIFT=%1
if "%SHIFT%"=="" set SHIFT=morning

echo [%date% %time%] 开始 System A 搜索 (%SHIFT%班) >> "%ROOT%\data\search_cron.log"
"%PYTHON%" "%ROOT%\scripts\hot_topic_search.py" --shift %SHIFT% >> "%ROOT%\data\search_cron.log" 2>&1
echo [%date% %time%] 完成 System A 搜索 (%SHIFT%班) >> "%ROOT%\data\search_cron.log"

echo [%date% %time%] 开始 DeepSeek 选题生成 (%SHIFT%班) >> "%ROOT%\data\search_cron.log"
"%PYTHON%" "%ROOT%\scripts\generate_topics.py" --shift %SHIFT% >> "%ROOT%\data\search_cron.log" 2>&1
echo [%date% %time%] 完成 DeepSeek 选题生成 (%SHIFT%班) >> "%ROOT%\data\search_cron.log"
