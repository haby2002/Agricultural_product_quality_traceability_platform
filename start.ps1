$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

# A terminal opened before Docker installation may still have the previous PATH.
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    foreach ($dockerDirectory in @(
        (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin'),
        (Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin')
    )) {
        if (Test-Path -LiteralPath (Join-Path $dockerDirectory 'docker.exe')) {
            $env:Path = $dockerDirectory + ';' + $env:Path
            break
        }
    }
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker Desktop is not installed or its CLI directory is unavailable.'
}

function Assert-Exit([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path -LiteralPath '.env')) {
    & python -c "import secrets; from pathlib import Path; Path('.env').write_text('MYSQL_ROOT_PASSWORD='+secrets.token_hex(24)+'\nLAB_READER_PASSWORD='+secrets.token_hex(24)+'\nOPENROUTER_API_KEY=\n',encoding='utf-8')"
    Assert-Exit 'Create local configuration'
}
& python -c "import secrets,re; from pathlib import Path; p=Path('.env'); s=p.read_text(encoding='utf-8'); k='LAB_VECTOR_PASSWORD='+secrets.token_hex(24); p.write_text(re.sub(r'(?m)^LAB_VECTOR_PASSWORD=.*$',k,s) if 'LAB_VECTOR_PASSWORD=' in s else s.rstrip()+'\n'+k+'\n',encoding='utf-8') if not re.search(r'(?m)^LAB_VECTOR_PASSWORD=.+$',s) else None"
Assert-Exit 'Configure PostgreSQL for report retrieval'

# Keep the teaching container separate from a Windows Ollama on port 11434.
& python -c "from pathlib import Path; import re; p=Path('.env'); s=p.read_text(encoding='utf-8'); s=re.sub(r'(?m)^OLLAMA_BASE_URL=http://(?:127.0.0.1|localhost):11434\s*$', 'OLLAMA_BASE_URL=http://127.0.0.1:11435', s); s=s.rstrip()+'\nOLLAMA_BASE_URL=http://127.0.0.1:11435\n' if not re.search(r'(?m)^OLLAMA_BASE_URL=.+$',s) else s; p.write_text(s,encoding='utf-8')"
Assert-Exit 'Configure dedicated teaching Ollama port'

if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    & python -m venv .venv
    Assert-Exit 'Create virtual environment'
}
& ./.venv/Scripts/python.exe -c "import flask,pymysql,dotenv,sqlglot,pg8000" 2>$null
if ($LASTEXITCODE -ne 0) {
    & ./.venv/Scripts/python.exe -m pip install -r requirements.txt
    Assert-Exit 'Install Python dependencies'
}

& docker compose --profile semantic up -d --wait
Assert-Exit 'Start teaching databases and local embedding service'

& docker compose exec -T mysql sh /docker-entrypoint-initdb.d/03-case2.sh
Assert-Exit 'Initialize batch association data'

& ./.venv/Scripts/python.exe -m flask --app app run --host 127.0.0.1 --port 5050
Assert-Exit 'Start Flask'
