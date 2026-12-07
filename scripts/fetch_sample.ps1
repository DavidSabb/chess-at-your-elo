# Download a small early Lichess month for pipeline development (a few MB).
param([string]$Month = "2013-01")
uv run python -m pipeline.collect.lichess $Month
