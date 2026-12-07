$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Assert-Exit([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path -LiteralPath '.env')) {
    & python -c "import secrets; from pathlib import Path; Path('.env').write_text('MYSQL_ROOT_PASSWORD='+secrets.token_hex(24)+'\nLAB_READER_PASSWORD='+secrets.token_hex(24)+'\nOPENROUTER_API_KEY=\n',encoding='utf-8')"
    Assert-Exit 'Create local configuration'
}
& python -c "import secrets,re; from pathlib import Path; p=Path('.env'); s=p.read_text(encoding='utf-8'); k='LAB_VECTOR_PASSWORD='+secrets.token_hex(24); p.write_text(re.sub(r'(?m)^LAB_VECTOR_PASSWORD=.*$',k,s) if 'LAB_VECTOR_PASSWORD=' in s else s.rstrip()+'\n'+k+'\n',encoding='utf-8') if not re.search(r'(?m)^LAB_VECTOR_PASSWORD=.+$',s) else None"
Assert-Exit 'Configure PostgreSQL for report retrieval'

if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    & python -m venv .venv
    Assert-Exit 'Create virtual environment'
}
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt
Assert-Exit 'Install Python dependencies'

& docker compose up -d --wait
Assert-Exit 'Start teaching database'

& docker compose exec -T mysql sh /docker-entrypoint-initdb.d/03-case2.sh
Assert-Exit 'Initialize batch association data'

& ./.venv/Scripts/python.exe -m flask --app app run --host 127.0.0.1 --port 5050
Assert-Exit 'Start Flask'
