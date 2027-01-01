#!/bin/sh
# Shows a Windows notification from WSL.
exec /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command '
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$kind = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
$toast = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($kind)
$text = $toast.GetElementsByTagName("text")
$null = $text.Item(0).AppendChild($toast.CreateTextNode("My Daily Grace Notes needs you"))
$null = $text.Item(1).AppendChild($toast.CreateTextNode("The YouTube job has a problem. To see it: .venv/bin/daily-notes youtube auto"))
$app = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($toast))
'
