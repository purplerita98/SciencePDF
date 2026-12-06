# Create a verified working copy of the pinned Knowledge pilot review run.
[CmdletBinding(PositionalBinding = $false)]
param([string]$Name)
$ErrorActionPreference = 'Stop'
if ($Name -cnotmatch '\Areview-workcopy-p2a-[a-z0-9][a-z0-9-]{0,55}\z') {
    throw 'Specify -Name explicitly as review-workcopy-p2a-<lowercase label>.'
}
$root = $PSScriptRoot
$work = Join-Path $root 'ui-work'
$source = Join-Path $work 'manual-review-check'
$target = Join-Path $work $Name
$meta = 'P2A-COPY-MANIFEST.json'
$db = Join-Path $root 'knowledge-work/verified-knowledge-manual-pilot-fixed.sqlite'

function Assert-Plain($Item) {
    if ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $($Item.FullName)" }
}
function Get-Tree([string]$Base) {
    $baseItem = Get-Item -LiteralPath $Base -Force
    Assert-Plain $baseItem
    if (-not $baseItem.PSIsContainer) { throw "Expected directory: $Base" }
    $items = [Collections.Generic.Dictionary[string,object]]::new([StringComparer]::Ordinal)
    $pending = [Collections.Generic.Stack[string]]::new()
    $pending.Push($Base)
    while ($pending.Count) {
        foreach ($entry in Get-ChildItem -LiteralPath ($pending.Pop()) -Force) {
            Assert-Plain $entry
            $rel = $entry.FullName.Substring($Base.Length + 1).Replace('\','/')
            if ($rel -ieq $meta) { throw "Reserved evidence name in input: $rel" }
            if ($entry.PSIsContainer) {
                $pending.Push($entry.FullName)
                $items.Add($rel, [ordered]@{path=$rel; kind='directory'})
            } else {
                $items.Add($rel, [ordered]@{path=$rel; kind='file'; bytes=$entry.Length; sha256=(Get-FileHash -LiteralPath $entry.FullName).Hash.ToLowerInvariant()})
            }
        }
    }
    [string[]]$keys = @($items.Keys)
    [Array]::Sort($keys, [StringComparer]::Ordinal)
    foreach ($key in $keys) { $items[$key] }
}
function Get-PilotFiles {
    foreach ($path in @($db, ($db + '-wal'), ($db + '-shm'), ($db + '-journal'), (Join-Path $root 'sciencepdf_logic/knowledge_pilot.py'))) {
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if ($null -eq $item) {
            if ($path -eq $db -or $path.EndsWith('.py')) { throw "Missing pilot file: $path" }
            [ordered]@{path=$path; exists=$false}
        } else {
            Assert-Plain $item
            if ($item.PSIsContainer) { throw "Expected pilot file: $path" }
            [ordered]@{path=$path; exists=$true; bytes=$item.Length; sha256=(Get-FileHash -LiteralPath $path).Hash.ToLowerInvariant()}
        }
    }
}
function To-CanonicalJson($InputObject) { ConvertTo-Json -InputObject $InputObject -Depth 12 -Compress }

# Fixed, read-only adapter to the existing Python contracts; no user text is executed.
$validator = @'
import hashlib, json, os, sys
from collections import Counter
from pathlib import Path

root, run = map(Path, sys.argv[1:3])
sys.path.insert(0, str(root))
def guard(event, args):
    if (event.startswith(('socket.', 'sqlite3.', 'subprocess.')) or
        event in ('os.remove', 'os.rename', 'os.mkdir', 'os.rmdir', 'os.link', 'os.symlink', 'os.chmod', 'os.utime', 'os.system', 'os.startfile') or
        event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC)):
        raise PermissionError('Read-only validator: ' + event)
sys.addaudithook(guard)
from sciencepdf_logic import knowledge_pilot as pilot
from sciencepdf_v4 import knowledge_store as store, review_engine as review

def require(ok, label):
    if not ok:
        raise ValueError(label)

def read(path):
    return json.loads(path.read_bytes())

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

try:
    require(pilot.RUN == root/'ui-work/manual-review-check' and
            pilot.DB == root/'knowledge-work/verified-knowledge-manual-pilot-fixed.sqlite' and
            pilot.Pilot.__init__.__defaults__ == (pilot.DB, pilot.RUN), 'pilot default paths changed')
    pack = store.collect(run)
    require(not pack['errors'] and all(x['ok'] for x in pack['integrity']), 'source/image integrity checks failed')
    require(pack['content_sha256'] == pilot.PIN, 'pilot content pin mismatch')
    engine = review.ReviewEngine(run)
    expected = {'p000023': 22, 'p000024': 22, 'p000025': 23}
    page_ids = engine.pages()
    require(expected.keys() <= set(page_ids), 'missing required pages')
    require(all(x.is_dir() and x.name in page_ids for x in (run/'review').iterdir()), 'unexpected journal path')
    pages = []
    for p in page_ids:
        directory = run/p
        src = directory/'source'
        journal = run/'review'/p
        control = engine._raw(p)
        snap, _ = engine.snapshot(p)
        v = engine.view(p)
        image = v['image_sha256']
        history = snap['history']
        expected_names = {f'{i:012}.json' for i in range(1, len(history)+1)}
        require((not journal.exists() and not expected_names) or
                (journal.is_dir() and {f.name for f in journal.iterdir()} == expected_names), p + ': unexpected or incomplete journal')
        bound = read(src/'_manifest.json')
        require(set(bound) == {'manifest.json', 'page.json', 'page.png'} and
                all(sha(src/name) == value for name, value in bound.items()), p + ': source submanifest mismatch')
        page = read(src/'page.json')
        ref = control['page_ref']
        require(page['document']['sha256'] == engine.document['document_id'] == ref['document_sha256'] and
                page['page']['physical'] == ref['physical'] == int(p[1:]) and
                page['bundle_id'] == ref['bundle_id'] and
                page['page']['render']['sha256'] == image == ref['render_sha256'] == bound['page.png'] and
                page['page']['render']['size_px'] == v['size_px'] and v['reviewable'], p + ': invalid page/render binding')
        control_sha = review.digest(control)
        draft = snap['draft_sha256']
        for event in history:
            require(event.get('image_sha256') == image and event.get('draft_sha256') == draft, p + ': event evidence mismatch')
            if event.get('engine') is not None:
                require(event['engine'] == review.VERSION and event.get('control_sha256') == control_sha and
                        event.get('human_confirmed') is True, p + ': invalid engine event binding')
        approved = [g for g in v['groups'] if g['state'] == 'approved']
        nodes = {n['id']: n for n in v['nodes']}
        if p in expected:
            require(len(v['groups']) == len(approved) == expected[p], p + ': incomplete approvals')
        for g in approved:
            src_info = g['source']
            require(not g['conflict'] and g['renderable'] and src_info['status'] == 'manual_region' and
                    src_info['image_sha256'] == image and store.bbox_ok(src_info['bbox'], *v['size_px']),
                    p + ': invalid approved-group source binding')
            for member in g['members']:
                node = nodes[member]
                event = node['approval'] or {}
                require(node['approved'] and event.get('action') == 'approve' and event.get('human_confirmed') is True and
                        event.get('group_id') == g['id'] and event.get('node_id') == member and
                        event.get('node_sha256') == node['node_sha256'] and event.get('draft_sha256') == draft and
                        event.get('image_sha256') == image, p + ': invalid approval binding')
        counts = Counter(u['verification_class'] for u in pack['units'] if u['page_id'] == p)
        pages.append(dict(page=p, groups=len(v['groups']), approved=len(approved), revision=v['revision'],
                          manual_region_approved=len(approved), classes=dict(sorted(counts.items())),
                          image_sha256=image, draft_binding_sha256=draft, control_binding_sha256=control_sha))
    print(json.dumps(dict(content_sha256=pack['content_sha256'], document_sha256=pack['document']['document_sha256'],
                          original_pdf_identity_sha256=engine.document['document_id'], integrity_checks=len(pack['integrity']),
                          pages=pages, warnings=pack['warnings'], stats=pack['stats']), sort_keys=True, ensure_ascii=True))
except (ValueError, KeyError, OSError, TypeError) as exc:
    print('P2A validation: ' + str(exc), file=sys.stderr)
    sys.exit(1)
'@
function Test-Run([string]$Path) {
    $line = $validator | & py.exe -3.13 -I -X utf8 -B - $root $Path
    if ($LASTEXITCODE -ne 0) { throw "Read-only review validation failed: $Path" }
    $line | ConvertFrom-Json
}

foreach ($ancestor in @($root, $work, (Split-Path -Parent $db))) { Assert-Plain (Get-Item -LiteralPath $ancestor -Force) }
if (Get-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue) { throw "Destination already exists: $target" }
$pilotBefore = @(Get-PilotFiles)
$before = @(Get-Tree $source)
$baseline = To-CanonicalJson $before
$sourceCheck = Test-Run $source
# Staging is outside ui-work (not launchable with the group-review starter).
$staging = (New-Item -ItemType Directory -Path (Join-Path $root ('.review-copy-staging-' + [guid]::NewGuid().ToString('N')))).FullName
try {
    foreach ($entry in $before) {
        $dst = Join-Path $staging $entry.path
        $src = Get-Item -LiteralPath (Join-Path $source $entry.path) -Force
        Assert-Plain $src
        if ($entry.kind -eq 'directory') {
            if (-not $src.PSIsContainer) { throw 'Source directory changed during copy' }
            [void][IO.Directory]::CreateDirectory($dst)
        } else {
            if ($src.PSIsContainer) { throw 'Source file changed during copy' }
            [IO.File]::Copy($src.FullName, $dst, $false)
        }
    }
    if ((To-CanonicalJson @(Get-Tree $staging)) -cne $baseline) { throw 'Copy tree differs from the source snapshot' }
    $copyCheck = Test-Run $staging
    if ((To-CanonicalJson $sourceCheck) -cne (To-CanonicalJson $copyCheck)) { throw 'Review summaries differ' }
    if ((To-CanonicalJson @(Get-Tree $source)) -cne $baseline) { throw 'Source changed during copy' }
    if ((To-CanonicalJson @(Get-PilotFiles)) -cne (To-CanonicalJson $pilotBefore)) { throw 'Pilot files changed during copy' }
    $utf8 = [Text.UTF8Encoding]::new($false)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = [BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($baseline))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
    $report = [ordered]@{
        schema='sciencepdf-review-workcopy-p2a-1'; utc=[DateTime]::UtcNow.ToString('o'); source='ui-work/manual-review-check'
        destination="ui-work/$Name"; file_count=@($before | Where-Object kind -eq 'file').Count
        tree_sha256=$hash; tree_hash_input='UTF-8 compact PowerShell JSON of entries, ordinal path order'
        entries=$before; review=$copyCheck; pilot_files=$pilotBefore
    }
    [IO.File]::WriteAllText((Join-Path $staging $meta), (ConvertTo-Json -InputObject $report -Depth 14), $utf8)
    # Directory.Move never replaces an existing target. No merge or fallback copy.
    [IO.Directory]::Move($staging, $target)
} catch {
    Write-Warning "Copy not published. Inspect the staging directory if it exists: $staging"
    throw
}
Write-Output "Published: $target"
Write-Output "Files: $($report.file_count) | Tree SHA-256: $hash"
Write-Output "Evidence: $target\$meta"
