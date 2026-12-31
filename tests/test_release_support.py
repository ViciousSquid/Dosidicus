"""Release inputs, version consistency, artifact completeness and credentials."""
import hashlib
import json
from pathlib import Path

import pytest

from tools.release_support import set_version, copy_runtime, collect_artifacts, validate_version


def test_version_is_consistent_across_desktop_and_android(tmp_path, monkeypatch):
    (tmp_path/'android/dosidicus_mobile').mkdir(parents=True)
    (tmp_path/'version').write_text('dosidicus: old\nbrain_tool: keep\n')
    (tmp_path/'android/buildozer.spec').write_text('version = old\nandroid.numeric_version = 1\n')
    (tmp_path/'android/dosidicus_mobile/__init__.py').write_text('__version__ = "old-mobile"\n')
    (tmp_path/'extras/vendor').mkdir(parents=True)
    (tmp_path/'extras/vendor/dosidicus_data.js').write_text(' "death_causes": [],\n "game_version": "old",\n "max": 1\n')
    monkeypatch.setenv('GITHUB_SHA', 'abc123')
    set_version(tmp_path, '3.2.7-canary.1')
    assert (tmp_path/'version').read_text() == 'dosidicus: 3.2.7-canary.1\nbrain_tool: keep\n'
    assert 'version = 3.2.7-canary.1\n' in (tmp_path/'android/buildozer.spec').read_text()
    assert 'android.numeric_version = 30207\n' in (tmp_path/'android/buildozer.spec').read_text()
    assert '3.2.7-canary.1-mobile' in (tmp_path/'android/dosidicus_mobile/__init__.py').read_text()
    assert (tmp_path/'extras/vendor/dosidicus_data.js').read_text() == (
        ' "death_causes": [],\n "game_version": "3.2.7-canary.1",\n "max": 1\n')
    assert json.loads((tmp_path/'release-info.json').read_text())['commit'] == 'abc123'


@pytest.mark.parametrize('version', ['', '../v3', '3.1.2\nkey=value', '3.1.2; echo test',
                                     'v3.1.2', '3.1', '03.1.2', '3.100.0', '3.0.100', '0.0.0'])
def test_invalid_release_versions_are_rejected(version):
    with pytest.raises(ValueError):
        validate_version(version)


def test_runtime_assembly_omits_repository_credentials_and_unrelated_builds(tmp_path):
    for name in ('images', 'src', 'plugins', '.git', 'android/releases'):
        (tmp_path/name).mkdir(parents=True)
        (tmp_path/name/'data.txt').write_text(name)
    (tmp_path/'config.ini').write_text('[General]\n')
    (tmp_path/'version').write_text('dosidicus: 3.2.7\n')
    target = tmp_path/'output'
    copy_runtime(tmp_path, target)
    assert (target/'images/data.txt').read_text() == 'images'
    assert (target/'src/data.txt').is_file()
    assert not (target/'.git').exists()
    assert not (target/'android').exists()
    assert not (target/'output').exists()


ARTIFACTS = ('Dosidicus-windows.zip', 'Dosidicus-windows-arm64.zip',
             'Dosidicus-macos-arm64.zip', 'Dosidicus-macos-arm64-debug.zip',
             'Dosidicus-macos-arm64.dmg', 'Dosidicus-macos-x64.dmg',
             'Dosidicus-macos-x64.zip', 'Dosidicus-macos-x64-debug.zip',
             'Dosidicus-macos-universal.dmg',
             'Dosidicus-linux.tar.gz', 'dosidicus-3.2.7-arm64-release.apk')


def test_release_requires_all_architectures_and_checksums_every_asset(tmp_path):
    source, target = tmp_path/'builds', tmp_path/'release'
    source.mkdir()
    for name in ARTIFACTS:
        (source/name).write_bytes(name.encode())
    collect_artifacts(source, target, '3.2.7')
    manifest = json.loads((target/'release-info.json').read_text())
    # All eleven builds are required; one download for each system is offered.
    assert manifest['artifacts'] == [
        'Dosidicus-3.2.7-android-arm64.apk', 'Dosidicus-3.2.7-linux-x64.tar.gz',
        'Dosidicus-3.2.7-macos-universal.dmg', 'Dosidicus-3.2.7-windows-arm64.zip',
        'Dosidicus-3.2.7-windows.zip']
    assert {p.name for p in target.iterdir()} == {
        *manifest['artifacts'], 'release-info.json', 'SHA256SUMS'}
    hashes = (target/'SHA256SUMS').read_text().splitlines()
    assert len(hashes) == 6
    for row in hashes:
        digest, name = row.split('  ')
        assert hashlib.sha256((target/name).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize('missing', ['Dosidicus-macos-arm64.dmg', 'Dosidicus-macos-x64.dmg',
                                     'Dosidicus-macos-universal.dmg'])
def test_release_requires_both_macos_installers(tmp_path, missing):
    source = tmp_path/'builds'; source.mkdir()
    for name in ARTIFACTS:
        if name != missing:
            (source/name).write_bytes(b'artifact')
    with pytest.raises(ValueError, match=missing):
        collect_artifacts(source, tmp_path/'release', '3.2.7')


def test_unsigned_android_output_cannot_satisfy_a_release(tmp_path):
    source = tmp_path/'builds'; source.mkdir()
    for name in ARTIFACTS[:-1]:
        (source/name).write_bytes(b'artifact')
    (source/'dosidicus-3.2.7-arm64-release-unsigned.apk').write_bytes(b'unsigned')
    with pytest.raises(ValueError, match='release.apk'):
        collect_artifacts(source, tmp_path/'release', '3.2.7')



# ---- the text of a release ----------------------------------------------------
def test_release_notes_give_the_changes_and_the_checksum_of_every_download(tmp_path):
    from tools.release_support import PUBLISHED, changelog_section, release_notes
    changelog = '# Changelog\n\n## 3.2.70\n\n- Later\n\n## 3.2.7\n\n- **New**\n   - Part\n\n### More\n\n## 3.2.6\n\n- Old\n'
    changes = changelog_section(changelog, '3.2.7')
    assert changes == '- **New**\n   - Part\n\n### More'
    assert changelog_section(changelog, '3.2.6') == '- Old'
    assert changelog_section(changelog, '3.2') == ''
    for suffix in PUBLISHED:
        (tmp_path/f'Dosidicus-3.2.7-{suffix}').write_bytes(suffix.encode())
    lines = release_notes(tmp_path, '3.2.7', changes).splitlines()
    assert lines[0].startswith('### 3.2.7 ([changelog](https://')
    assert lines[2] == '- **New**'
    table = lines[lines.index('| File | SHA-256 |') + 2:]
    assert table == [f"| `Dosidicus-3.2.7-{s}` | `{hashlib.sha256(s.encode()).hexdigest()}` |"
                     for s in PUBLISHED]
    (tmp_path/'Dosidicus-3.2.7-android-arm64.apk').unlink()
    with pytest.raises(FileNotFoundError):
        release_notes(tmp_path, '3.2.7', changes)


def test_the_release_workflow_takes_its_version_from_the_version_file(tmp_path):
    from tools.release_support import plan_release
    root = _root(tmp_path, '3.5.1')
    signed = {'HAS_KEYSTORE': 'true'}
    assert plan_release(signed, root) == {'version': '3.5.1', 'tag': 'v3.5.1', 'prerelease': 'false'}
    assert plan_release(dict(signed, REQUESTED_TAG='v3.6.0-canary.1'), root) == {
        'version': '3.6.0-canary.1', 'tag': 'v3.6.0-canary.1', 'prerelease': 'true'}
    assert plan_release(dict(signed, REQUESTED_PRERELEASE='true'), root)['prerelease'] == 'true'
    with pytest.raises(ValueError, match='start with v'):
        plan_release(dict(signed, REQUESTED_TAG='3.6.0'), root)
    with pytest.raises(ValueError, match='already released'):
        plan_release(signed, root, lambda tag: tag == 'v3.5.1')
    with pytest.raises(ValueError, match='ANDROID_KEYSTORE_BASE64'):
        plan_release({}, root)


def test_the_release_workflow_waits_for_every_platform():
    yaml = pytest.importorskip('yaml')
    root = Path(__file__).resolve().parents[1] / '.github' / 'workflows'
    jobs = yaml.safe_load((root / 'release.yml').read_text())['jobs']
    assert set(jobs['publish']['needs']) == {'prepare', 'desktop', 'windows-arm64', 'android'}


def test_the_build_copies_no_tool_that_is_not_there():
    """A file deleted from tools/ stopped the macOS builds, an hour into a release."""
    import re
    root = Path(__file__).resolve().parents[1]
    for flow in (root / '.github' / 'workflows').glob('*.yml'):
        for name in re.findall(r'\b(?:cp|bash|python3?) (tools/[\w./-]+)', flow.read_text()):
            assert (root / name).is_file(), f'{flow.name}: {name}'


# ---- a build run by hand is a release ---------------------------------------
from tools.release_support import plan_build      # noqa: E402

BY_HAND = {'BY_HAND': 'true', 'HAS_KEYSTORE': 'true', 'GITHUB_RUN_NUMBER': '74'}


def _root(tmp_path, version='3.2.0'):
    (tmp_path / 'version').write_text(f'dosidicus: {version}\nbrain_tool: 20.10.26\n')
    return tmp_path


def test_a_build_run_by_hand_is_a_prerelease_named_after_the_version_and_the_run(tmp_path):
    assert plan_build(BY_HAND, _root(tmp_path)) == {
        'version': '3.2.0-build.74', 'tag': 'v3.2.0-build.74',
        'prerelease': 'true', 'release': 'true'}
    # A four-part version file still gives a version Android can take.
    assert plan_build(BY_HAND, _root(tmp_path, '3.2.0.0'))['tag'] == 'v3.2.0-build.74'


def test_a_tag_typed_in_is_used_and_is_stable_unless_asked_otherwise(tmp_path):
    root = _root(tmp_path)
    assert plan_build(dict(BY_HAND, REQUESTED_TAG='v3.2.1'), root) == {
        'version': '3.2.1', 'tag': 'v3.2.1', 'prerelease': 'false', 'release': 'true'}
    assert plan_build(dict(BY_HAND, REQUESTED_TAG='v3.2.1', REQUESTED_PRERELEASE='true'),
                      root)['prerelease'] == 'true'
    for bad in ('3.2.1', 'vlatest', 'v3.2'):
        with pytest.raises(ValueError):
            plan_build(dict(BY_HAND, REQUESTED_TAG=bad), root)
    with pytest.raises(ValueError, match='already exists'):
        plan_build(dict(BY_HAND, REQUESTED_TAG='v3.2.1'), root, lambda tag: tag == 'v3.2.1')


def test_without_the_signing_key_nothing_is_built_and_the_reason_is_given(tmp_path):
    with pytest.raises(ValueError, match='ANDROID_KEYSTORE_BASE64'):
        plan_build(dict(BY_HAND, HAS_KEYSTORE='false'), _root(tmp_path))


def test_a_push_only_builds_and_a_called_build_leaves_publishing_to_its_caller(tmp_path):
    root = _root(tmp_path)
    assert plan_build({'BY_HAND': 'false'}, root) == {
        'version': '', 'tag': '', 'prerelease': 'false', 'release': 'false'}
    assert plan_build({'CALLED_WITH_VERSION': '3.1.3-canary.1', 'BY_HAND': 'false'}, root) == {
        'version': '3.1.3-canary.1', 'tag': '', 'prerelease': 'false', 'release': 'false'}


def test_the_build_workflow_publishes_only_after_every_build_and_shares_the_publish_step():
    yaml = pytest.importorskip('yaml')      # PyYAML: installed where the release tests run
    root = Path(__file__).resolve().parents[1] / '.github' / 'workflows'
    build = yaml.safe_load((root / 'build-nuitka.yml').read_text())
    jobs = build['jobs']
    assert set(jobs['release']['needs']) == {'plan', 'build', 'macos-universal-intel',
                                             'windows-arm64', 'android'}
    for name in ('windows-arm64', 'android', 'release'):
        assert jobs[name]['if'] == "needs.plan.outputs.release == 'true'"
    assert jobs['release']['uses'] == './.github/workflows/publish-release.yml'
    assert jobs['android']['uses'] == './.github/workflows/android-release.yml'
    assert jobs['release']['permissions'] == {'contents': 'write'}
    release = yaml.safe_load((root / 'release.yml').read_text())
    assert release['jobs']['publish']['uses'] == jobs['release']['uses']


def test_no_called_workflow_asks_for_more_than_its_caller_was_given():
    """GitHub will not start a run ("startup failure", no jobs at all) if a
    job in a called workflow asks for a permission its caller's job does not
    have - even a job that would be skipped. That stopped "Release all
    platforms" once the build learned to publish."""
    yaml = pytest.importorskip('yaml')      # PyYAML: installed where the release tests run
    root = Path(__file__).resolve().parents[1] / '.github' / 'workflows'
    flows = {p.name: yaml.safe_load(p.read_text()) for p in root.glob('*.yml')}
    rank = {'none': 0, 'read': 1, 'write': 2}

    def wanted(flow, job):
        return job.get('permissions', flow.get('permissions', {})) or {}

    def check(name, granted, trail):
        flow = flows[name]
        for job_name, job in flow['jobs'].items():
            asks = wanted(flow, job) if ('permissions' in job or 'permissions' in flow) else granted
            for scope, level in asks.items():
                assert rank[level] <= rank[granted.get(scope, 'none')], (
                    f"{' > '.join(trail + [name])}: job {job_name} asks for {scope}: {level}")
            if 'uses' in job and job['uses'].startswith('./.github/workflows/'):
                check(job['uses'].rsplit('/', 1)[1], asks, trail + [name])

    for name, flow in flows.items():
        for job_name, job in flow['jobs'].items():
            if 'uses' in job and job['uses'].startswith('./.github/workflows/'):
                top = wanted(flow, job) if ('permissions' in job or 'permissions' in flow) \
                    else {'contents': 'write', 'actions': 'write'}
                check(job['uses'].rsplit('/', 1)[1], top, [f'{name}:{job_name}'])


def test_every_build_ships_the_laboratory_tools(tmp_path):
    """extras/ goes into the runtime data of every platform's build, whole
    and without caches, and a build that would lack part of it fails."""
    import shutil
    from pathlib import Path
    from tools.release_support import RUNTIME
    root = Path(__file__).resolve().parents[1]
    assert 'extras' in RUNTIME
    for name in ('images', 'src', 'plugins'):
        (tmp_path / name).mkdir()
    (tmp_path / 'config.ini').write_text('[General]\n')
    (tmp_path / 'version').write_text('dosidicus: 3.5.0\n')
    shutil.copytree(root / 'extras', tmp_path / 'extras')
    (tmp_path / 'extras' / '__pycache__').mkdir(exist_ok=True)
    (tmp_path / 'extras' / '__pycache__' / 'x.pyc').write_bytes(b'x')
    target = tmp_path / 'output'
    copy_runtime(tmp_path, target)
    shipped = target / 'extras'
    for name in ('Laboratory.html', 'SaveViewer.html', 'SquidBreeder.html', 'README.md'):
        assert (shipped / name).read_bytes() == (root / 'extras' / name).read_bytes()
    # every script a page loads from beside itself went with it
    import re
    for page in shipped.glob('*.html'):
        for source in re.findall(r'<script[^>]+src="([^"]+)"', page.read_text(encoding='utf-8')):
            assert (shipped / source).is_file(), f'{page.name}: {source}'
    assert not (shipped / '__pycache__').exists()
    # a tree with the tools but missing a piece does not make a release
    (tmp_path / 'extras' / 'vendor' / 'lab.js').unlink()
    with pytest.raises(ValueError, match='extras/vendor/lab.js'):
        copy_runtime(tmp_path, tmp_path / 'second')
    # each platform's build assembles its data through that one function
    workflows = root / '.github' / 'workflows'
    assert 'release_support.py runtime' in (workflows / 'build-nuitka.yml').read_text()
    arm = (workflows / 'build-windows-arm64.yml').read_text()
    assert 'release_support.py runtime' in arm and '"extras"' in arm


def test_the_game_finds_and_opens_the_laboratory(tmp_path, monkeypatch):
    import inspect
    from pathlib import Path
    from src import extras_path
    root = Path(__file__).resolve().parents[1]
    assert extras_path.laboratory_page() == root / 'extras' / 'Laboratory.html'
    # a Mac app works from its data folder, where the app's extras are linked
    from src import macos_runtime
    assert 'extras' in macos_runtime._READ_ONLY_DIRECTORIES
    resources = tmp_path / 'Dosidicus.app' / 'Contents' / 'MacOS'
    (resources / 'extras').mkdir(parents=True)
    (resources / 'extras' / 'Laboratory.html').write_text('<html></html>')
    (resources / 'Dosidicus').write_text('')
    home = tmp_path / 'data'
    before = Path.cwd()
    try:
        assert macos_runtime.prepare_macos_runtime(executable=resources / 'Dosidicus', data_dir=home) == home
        assert (home / 'extras' / 'Laboratory.html').is_file()
        # found from the working folder when it is nowhere beside the program
        monkeypatch.setattr(extras_path, '__file__', str(tmp_path / 'elsewhere' / 'src' / 'extras_path.py'))
        monkeypatch.setattr(extras_path.sys, 'executable', str(tmp_path / 'elsewhere' / 'python'))
        monkeypatch.setattr(extras_path.sys, 'argv', [str(tmp_path / 'elsewhere' / 'main.py')])
        assert extras_path.laboratory_page().resolve() == (resources / 'extras' / 'Laboratory.html').resolve()
    finally:
        import os
        os.chdir(before)
    from src.ui import Ui
    assert 'laboratory_page()' in inspect.getsource(Ui.open_laboratory_page)
    source = inspect.getsource(Ui)
    assert 'self.laboratory_page_action.triggered.connect(self.open_laboratory_page)' in source
    import importlib
    for code in ('en', 'de', 'es', 'fr', 'ja', 'zh', 'ml'):
        assert importlib.import_module(f'translations.{code}').translations.get('lab_page'), code
