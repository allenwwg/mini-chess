$env:PYTHONPATH = 'e:\works\chess\_deps'
Start-Process -FilePath 'E:\works\stocker\.py312\tools\python.exe' `
    -ArgumentList 'chess_server.py' `
    -WorkingDirectory 'e:\works\chess' `
    -WindowStyle Hidden
Start-Sleep -Seconds 4
$listener = netstat -ano | Select-String ':5000'
if ($listener) {
    Write-Output ('UI_UP ' + (($listener | Select-Object -First 1).ToString()))
} else {
    Write-Output 'UI_NOT_LISTENING'
}
