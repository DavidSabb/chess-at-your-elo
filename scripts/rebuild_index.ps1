# Parse a PGN dump into staging, then build an index from that dump alone.
# For the full index (config/pipeline.yaml, index.corpora): uv run python -m pipeline.index.build
# Usage: .\scripts\rebuild_index.ps1 data\raw\lichess_db_standard_rated_2013-01.pgn.zst
param([Parameter(Mandatory = $true)][string]$Pgn, [int]$Limit = 0)
$ErrorActionPreference = "Stop"
$Corpus = (Split-Path $Pgn -Leaf) -replace "\.pgn(\.zst)?$", ""
if ($Limit -gt 0) { uv run python -m pipeline.parse.run_parse $Pgn --limit $Limit }
else { uv run python -m pipeline.parse.run_parse $Pgn }
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
uv run python -m pipeline.index.build --corpus $Corpus
