# Автозапуск

## Windows

Для приложения проще всего включить тумблер **«Автозапуск»** во вкладке «Настройки»: он создаёт
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\DownloadsSorter.vbs`, который тихо
запускает exe при входе в систему. Выключение — тем же тумблером.

Для CLI-демона — задача Планировщика:

```powershell
$action  = New-ScheduledTaskAction -Execute "pythonw.exe" `
  -Argument "C:\sorter\main.py run --config C:\sorter\config.yaml" `
  -WorkingDirectory "C:\sorter"
$trigger = New-ScheduledTaskTrigger -AtLogOn
Register-ScheduledTask -TaskName "DownloadsSorter" -Action $action -Trigger $trigger -RunLevel Limited
```

## macOS

`~/Library/LaunchAgents/com.local.downloads-sorter.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.local.downloads-sorter</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>/Users/me/sorter/main.py</string>
    <string>run</string>
    <string>--config</string>
    <string>/Users/me/sorter/config.yaml</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict></plist>
```

```bash
launchctl load ~/Library/LaunchAgents/com.local.downloads-sorter.plist
```

## Linux

`~/.config/systemd/user/downloads-sorter.service`:

```ini
[Unit]
Description=Downloads sorter
After=default.target

[Service]
ExecStart=/usr/bin/python3 /home/me/sorter/main.py run --config /home/me/sorter/config.yaml
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now downloads-sorter
```
