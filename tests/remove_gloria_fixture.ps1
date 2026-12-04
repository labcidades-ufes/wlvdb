param(
  [Parameter(Mandatory = $true)][string]$LiteralPath,
  [Parameter(Mandatory = $true)][string]$CampaignRoot
)
$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$campaign = [IO.Path]::GetFullPath($CampaignRoot).TrimEnd('\', '/')
$target = [IO.Path]::GetFullPath($LiteralPath).TrimEnd('\', '/')
$scratch = [IO.Path]::GetFullPath((Join-Path $campaign 'scratch')).TrimEnd('\', '/')
if ([IO.Path]::GetDirectoryName($campaign) -ne (Join-Path $repo 'temp') -or
    [IO.Path]::GetFileName($campaign) -eq '054') { throw 'Invalid fixture campaign root' }
$record = Get-Content -LiteralPath (Join-Path $campaign '.campaign.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($record.schema -ne 'wlv-campaign/1' -or $record.id -ne [IO.Path]::GetFileName($campaign) -or
    $record.status -ne 'active') { throw 'An active current-repository campaign is required' }
if ([IO.Path]::GetDirectoryName($target) -ne $scratch -or
    [IO.Path]::GetFileName($target) -notmatch '^gloria-(export|sources|series)-test-[0-9a-f]{32}$') {
  throw 'Only one exact GLORIA fixture with an approved prefix is allowed'
}
# Check every ancestor before resolving or deleting the fixture.
$ancestor = $target
while ($ancestor) {
  $item = Get-Item -LiteralPath $ancestor -Force
  if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse point rejected: $ancestor" }
  $ancestor = [IO.Path]::GetDirectoryName($ancestor)
}
function Assert-FixtureTree([string]$directory) {
  foreach ($item in Get-ChildItem -LiteralPath $directory -Force) {
    $resolved = [IO.Path]::GetFullPath($item.FullName)
    if (-not $resolved.StartsWith($target + '\', [StringComparison]::OrdinalIgnoreCase) -or
        ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
      throw "Unsafe fixture descendant: $resolved"
    }
    if ($item.PSIsContainer) { Assert-FixtureTree $resolved }
  }
}
Assert-FixtureTree $target
Remove-Item -LiteralPath $target -Recurse -Force
if (Test-Path -LiteralPath $target) { throw 'Fixture cleanup did not finish' }
