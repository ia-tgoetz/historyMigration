# Usage: . gw.ps1 ; Invoke-Gw <module> <function> '<kwargsJson>'   (module relative to exchange.historyMigration)
$env:GATEWAY = "http://histcentral83.localtest.me"
function Invoke-Gw([string]$module, [string]$function, [string]$kwargs = "{}") {
	$escaped = $kwargs.Replace("'", "'\''")
	& "C:\Program Files\Git\bin\bash.exe" -c "cd '/c/Users/tgoetz/Documents/GitHub Project/active/ignition-claude-harness/projects/historyMigration' && ../../shared/gateway-api/run-script.sh HistoryMigration exchange.historyMigration.$module $function '$escaped'"
}
function Get-GwResult([string]$name) { docker exec histcentral83 cat "/tmp/hmtest/$name.json" }
