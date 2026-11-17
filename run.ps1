param(
    [int]$Port = 8000,
    [switch]$Reload
)

$env:DASHSCOPE_ENV_FILE = "D:\AI_ProjX\.env\.env.dashscope"
$arguments = @("-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port", "$Port")
if ($Reload) {
    $arguments += "--reload"
}

python @arguments
