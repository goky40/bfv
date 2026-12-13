$Root = $PSScriptRoot
$Model = "qwen25-stable:latest"

$excluded = ".git", ".venv", "node_modules", "__pycache__", "cache", "logs", "debug_frames", "screenshots", "gemini_review_txt"
$excludedFiles = "config.json"
$extensions = ".py", ".js", ".ts", ".tsx", ".json", ".md", ".html", ".css"

$files = Get-ChildItem $Root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object {
        $skip = $false
        foreach ($folder in $excluded) {
            if ($_.FullName -like "*\$folder\*") { $skip = $true }
        }
        -not $skip -and $_.Name -notin $excludedFiles -and $extensions -contains $_.Extension.ToLower()
    } |
    Select-Object -First 40

$contextParts = foreach ($file in $files) {
    $relative = $file.FullName.Substring($Root.Length).TrimStart("\")
    $content = Get-Content $file.FullName -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
    if ($content) { "--- File: $relative ---`n$content" }
}

$context = ($contextParts -join "`n`n")
if ($context.Length -gt 120000) {
    $context = $context.Substring(0, 120000)
}

$history = @()

while ($true) {
    $question = Read-Host "You"

    if ($question -match "^(bye|exit|/bye)$") {
        break
    }

    $history += @{ role = "user"; content = $question }

    $messages = @(
        @{
            role = "system"
            content = "Answer concisely. Use this project context: $context"
        }
    ) + $history

    $body = @{
        model = $Model
        messages = $messages
        stream = $false
    } | ConvertTo-Json -Depth 10 -Compress

    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes($body)

        $response = Invoke-RestMethod `
            -Uri "http://127.0.0.1:11434/api/chat" `
            -Method Post `
            -ContentType "application/json; charset=utf-8" `
            -Body $bytes

        $answer = $response.message.content
        Write-Host ""
        Write-Host $answer
        Write-Host ""

        $history += @{ role = "assistant"; content = $answer }
    }
    catch {
        Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
    }
}
