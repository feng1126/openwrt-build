#!/usr/bin/env python3
"""Regression checks for cache reuse and content-driven invalidation."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cache', ROOT / 'scripts/hg-build-cache.py')
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


class IncrementalBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tree = self.root / 'openwrt'
        self.tree.mkdir()
        self.state = self.tree / '.hg-build-cache'
        self.state.mkdir()
        self.put('target/linux/airoha/Makefile', 'KERNEL_PATCHVER:=6.18\n')
        self.put('package/network/utils/iwinfo/Makefile', 'iwinfo recipe\n')
        self.put('package/custom/mtwifi-an7581/Makefile', 'vendor recipe\n')
        self.put('package/custom/mtwifi-an7581/patches/008.patch', 'old patch\n')
        self.put('.config', 'CONFIG_TARGET_airoha=y\nCONFIG_KERNEL_TEST=y\n')
        self.put('staging_dir/toolchain/sentinel', 'keep compiler')
        self.put('build_dir/target/unchanged/sentinel', 'keep objects')
        self.put('.ccache/sentinel', 'keep ccache')
        subprocess.run(['git', 'init', '-q', str(self.tree)], check=True)
        subprocess.run(['git', 'add', 'target', 'package/network'], cwd=self.tree, check=True)
        cache.begin(self.tree, self.state)
        cache.finish(self.tree, self.state)
        self.assertIn('target/linux/clean', self.targets())
        self.commit()

    def put(self, name, text):
        path = self.tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def targets(self):
        return (self.state / 'clean-targets').read_text().splitlines()

    def commit(self):
        (self.state / 'pending.json').replace(self.state / 'prepared.json')

    def verify_caches(self):
        for name in ('staging_dir/toolchain/sentinel',
                     'build_dir/target/unchanged/sentinel', '.ccache/sentinel'):
            self.assertTrue((self.tree / name).is_file())

    def test_unchanged_reapplication_preserves_mtime_and_objects(self):
        path = self.tree / 'package/network/utils/iwinfo/Makefile'
        old_time = path.stat().st_mtime_ns
        cache.begin(self.tree, self.state)
        path.write_text(path.read_text())
        os.utime(path, ns=(old_time + 100000, old_time + 100000))
        cache.finish(self.tree, self.state)
        self.assertEqual(path.stat().st_mtime_ns, old_time)
        self.assertEqual(self.targets(), [])
        self.verify_caches()

    def test_patch_content_change_with_old_timestamp_cleans_only_vendor(self):
        cache.begin(self.tree, self.state)
        patch = self.put('package/custom/mtwifi-an7581/patches/008.patch', 'new patch\n')
        os.utime(patch, ns=(1, 1))
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), ['package/custom/mtwifi-an7581/clean'])
        self.assertGreater(patch.stat().st_mtime_ns, 1)
        self.verify_caches()

    def test_deleted_patch_is_detected(self):
        cache.begin(self.tree, self.state)
        (self.tree / 'package/custom/mtwifi-an7581/patches/008.patch').unlink()
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), ['package/custom/mtwifi-an7581/clean'])

    def test_retired_managed_package_removed_before_defconfig(self):
        previous = cache.load(self.state / 'prepared.json')
        previous['managed_packages'] = ['retired', 'mtwifi-an7581']
        cache.save(self.state / 'prepared.json', previous)
        self.put('package/custom/retired/Makefile', 'old package\n')
        self.put('package/custom/luci-theme-argon/Makefile', 'user supplied theme\n')
        cache.begin(self.tree, self.state)
        cache.save(self.state / 'synced-packages.json', ['mtwifi-an7581'])
        cache.prune_packages(self.tree, self.state)
        self.assertFalse((self.tree / 'package/custom/retired').exists())
        self.assertTrue((self.tree / 'package/custom/mtwifi-an7581/Makefile').exists())
        self.assertTrue((self.tree / 'package/custom/luci-theme-argon/Makefile').exists())

    def test_kernel_patch_change_keeps_toolchain(self):
        cache.begin(self.tree, self.state)
        self.put('target/linux/airoha/patches-6.18/999-new.patch', 'new kernel patch\n')
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), ['target/linux/clean'])
        self.verify_caches()

    def test_kernel_config_change_invalidates_kernel(self):
        cache.begin(self.tree, self.state)
        self.put('.config', 'CONFIG_TARGET_airoha=y\n# CONFIG_KERNEL_TEST is not set\n')
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), ['target/linux/clean'])

    def test_userspace_config_change_does_not_clean_kernel(self):
        cache.begin(self.tree, self.state)
        with (self.tree / '.config').open('a') as stream:
            stream.write('CONFIG_PACKAGE_example=y\n')
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), [])

    def test_failed_clean_does_not_accept_pending_state(self):
        for _ in range(2):
            cache.begin(self.tree, self.state)
            self.put('package/custom/mtwifi-an7581/patches/008.patch', 'new patch\n')
            cache.finish(self.tree, self.state)
            self.assertEqual(self.targets(), ['package/custom/mtwifi-an7581/clean'])
            # Deliberately do not commit, as when make clean fails or is interrupted.

    def test_generated_core_patch_recreation_and_deletion(self):
        name = 'target/linux/airoha/patches-6.18/999-generated.patch'
        cache.begin(self.tree, self.state)
        path = self.put(name, 'generated patch\n')
        cache.finish(self.tree, self.state)
        self.commit()
        old_time = path.stat().st_mtime_ns
        cache.begin(self.tree, self.state)
        self.assertFalse(path.exists())
        self.put(name, 'generated patch\n')
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), [])
        self.assertEqual(path.stat().st_mtime_ns, old_time)
        self.commit()
        cache.begin(self.tree, self.state)
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), ['target/linux/clean'])

    def test_feed_change_maps_to_installed_recipe(self):
        name = 'feeds/packages/net/example/Makefile'
        self.put(name, 'feed recipe\n')
        link = self.tree / 'package/feeds/packages/example'
        link.parent.mkdir(parents=True)
        link.symlink_to(self.tree / 'feeds/packages/net/example')
        cache.begin(self.tree, self.state)
        cache.finish(self.tree, self.state)
        self.commit()
        cache.begin(self.tree, self.state)
        self.put(name, 'updated feed recipe\n')
        cache.finish(self.tree, self.state)
        self.assertEqual(self.targets(), ['package/feeds/packages/example/clean'])

    def test_exact_mirror_removes_stale_files_and_preserves_unchanged(self):
        source = self.root / 'source'
        (source / 'patches').mkdir(parents=True)
        (source / 'Makefile').write_text('recipe\n')
        (source / 'patches/008.patch').write_text('current\n')
        target = self.tree / 'package/custom/mtwifi-an7581'
        (target / 'mtwifi-an7581').mkdir()
        (target / 'patches/obsolete.patch').write_text('obsolete\n')
        cache.sync_package(source, target)
        unchanged = (target / 'Makefile').stat().st_mtime_ns
        cache.sync_package(source, target)
        self.assertFalse((target / 'mtwifi-an7581').exists())
        self.assertFalse((target / 'patches/obsolete.patch').exists())
        self.assertEqual((target / 'Makefile').stat().st_mtime_ns, unchanged)
        (source / 'patches/008.patch').unlink()
        cache.sync_package(source, target)
        self.assertFalse((target / 'patches/008.patch').exists())

    def test_mirror_handles_file_directory_and_link_type_changes(self):
        source = self.root / 'source'
        source.mkdir()
        (source / 'Makefile').write_text('recipe\n')
        (source / 'files').mkdir()
        (source / 'files/program').write_text('executable\n')
        (source / 'files/program').chmod(0o755)
        target = self.root / 'target'
        target.mkdir()
        (target / 'files').symlink_to(self.root / 'do-not-touch')
        cache.sync_package(source, target)
        self.assertTrue((target / 'files').is_dir())
        self.assertFalse((target / 'files').is_symlink())
        self.assertEqual((target / 'files/program').stat().st_mode & 0o777, 0o755)
        (source / 'files/program').unlink()
        (source / 'files/program').mkdir()
        cache.sync_package(source, target)
        self.assertTrue((target / 'files/program').is_dir())
        (source / 'files/program').rmdir()
        (source / 'files/program').symlink_to('missing')
        cache.sync_package(source, target)
        self.assertTrue((target / 'files/program').is_symlink())


if __name__ == '__main__':
    unittest.main()
