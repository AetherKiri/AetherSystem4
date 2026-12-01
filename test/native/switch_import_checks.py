"""Exercise the hub's local import without libnx or commercial game data."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile


def iso9660(files, *, raw=False, joliet=False):
    def both(number, size):
        return number.to_bytes(size, "little") + number.to_bytes(size, "big")

    def record(name, block, length, flags=0):
        result = bytearray(33 + len(name) + (1 - len(name) % 2))
        result[0] = len(result)
        result[2:10] = both(block, 4)
        result[10:18] = both(length, 4)
        result[25] = flags
        result[28:32] = both(1, 2)
        result[32] = len(name)
        result[33:33 + len(name)] = name
        return result

    sectors = [bytearray(2048) for _ in range(24 + len(files))]
    root = record(b"\0", 20, 2048, 2)
    for i, kind in enumerate([1, 2, 255] if joliet else [1, 255], 16):
        descriptor = sectors[i]
        descriptor[:7] = bytes([kind]) + b"CD001\1"
        descriptor[128:132] = both(2048, 2)
        descriptor[156:190] = root
        if kind == 2:
            descriptor[88:91] = b"%/E"
    directory = root + record(b"\1", 20, 2048, 2)
    for block, (name, contents) in enumerate(files.items(), 24):
        identifier = (name + ";1").encode("utf-16-be" if joliet else "ascii")
        directory += record(identifier, block, len(contents))
        sectors[block][:len(contents)] = contents
    sectors[20][:len(directory)] = directory
    if raw:
        return b"".join(bytes(16) + sector + bytes(2352 - 16 - 2048) for sector in sectors)
    return b"".join(sectors)


class SwitchImportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.runner = Path(cls.tmp.name) / "import"
        hub = Path(__file__).resolve().parents[3] / "cmake/switch/hub"
        zlib = ["-lz"]
        devkitpro = os.environ.get("DEVKITPRO")
        if devkitpro and not Path("/usr/include/zlib.h").exists():
            headers = Path(devkitpro) / "portlibs/switch/include"
            zlib = ["-idirafter", str(headers), "-l:libz.so.1"]
        subprocess.run(
            ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-I", str(hub),
             *(str(hub / source) for source in
               ("model.c", "fs_util.c", "install_transaction.c", "local_import.c", "import_zip.c", "import_iso.c", "import_fdi.c")),
             "-x", "c", "-", *zlib, "-Wl,--wrap=rename", "-o", str(cls.runner)],
            input=r"""
#include "install_transaction.h"
#include "local_import.h"
#include "fs_util.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

int __real_rename(const char *, const char *);

int __wrap_rename(const char *source, const char *dest)
{
    struct stat st;
    if (getenv("NO_DIR_RENAME") && !lstat(source, &st) && S_ISDIR(st.st_mode)) {
        errno = ENOSYS;
        return -1;
    }
    return __real_rename(source, dest);
}

static bool update(void *data, const char *detail, uint64_t current, uint64_t total)
{
    (void)total;
    return !data || !current || strcmp(detail, "Demo.ain");
}

int main(int argc, char **argv)
{
    if (argc == 3 && !strcmp(argv[2], "--recover"))
        return hub_install_recover(argv[1]) ? 0 : 1;
    if (argc == 4 && !strcmp(argv[3], "--publish"))
        return hub_rename_dir(argv[1], argv[2]) ? 1 : 0;
    ImportCallbacks cb = {.data = argc > 3 ? argv[3] : NULL, .update = update};
    HubGame game;
    char error[160];
    if (hub_local_import(argv[1], argv[2], &cb, &game, error)) {
        puts(game.instance_id);
        return 0;
    }
    puts(error);
    return 1;
}
""", text=True, check=True,
        )

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.tmp.name)
        self.addCleanup(tmp.cleanup)
        self.sd = Path(tmp.name)
        self.library = self.sd / "library"
        self.library.mkdir()

    def run_import(self, source, *, result=0, cancel=False, no_dir_rename=False):
        args = [self.runner, self.library, source]
        if cancel:
            args.append("cancel")
        env = dict(os.environ, NO_DIR_RENAME="1") if no_dir_rename else None
        run = subprocess.run(args, text=True, capture_output=True, env=env)
        self.assertEqual(run.returncode, result, run.stdout + run.stderr)
        self.assertFalse((self.library / ".local-import-v1").exists())
        return run.stdout.strip()

    def test_folder_detection_pruning_cancel_and_duplicate(self):
        source = self.sd / "Demo"
        source.mkdir()
        (source / "System40.ini").write_text('CodeName = "Demo.ain"\n')
        (source / "Demo.ain").write_bytes(b"stub")
        (source / "uninstaller.exe").touch()
        (source / "test.DLL").touch()
        (source / ".xsys35rc").write_text("keep")
        (source / "SaveData").mkdir()
        (source / "SaveData/OldSave").touch()
        (source / "link").symlink_to(source / "Demo.ain")
        self.run_import(source, result=1, cancel=True)
        self.assertFalse((self.library / "xsystem4/games/Demo").exists())
        self.assertEqual(self.run_import(source), "local:xsystem4:Demo")
        installed = self.library / "xsystem4/games/Demo"
        self.assertEqual({p.name for p in installed.iterdir()}, {"System40.ini", "Demo.ain", ".xsys35rc"})
        (source / "Demo.ain").write_bytes(b"replacement")
        self.assertIn("already installed", self.run_import(source, result=1))
        self.assertEqual((installed / "Demo.ain").read_bytes(), b"stub")
        self.assertTrue((source / "SaveData/OldSave").exists())

    def test_configured_chs_and_legacy_data(self):
        source = self.sd / "CHS"
        source.mkdir()
        (source / "System40.ini").write_text('CodeName = "data\\中文.chs"\n')
        (source / "中文.chs").write_bytes(b"stub")
        self.assertEqual(self.run_import(source), "local:xsystem4:CHS")
        legacy = self.sd / "Legacy"
        legacy.mkdir()
        (legacy / "ADISK.DAT").write_bytes(b"\1\0\2\0" + bytes(300))
        self.run_import(legacy, result=1)
        (legacy / "ACG0.DAT").write_bytes(b"data")
        self.assertEqual(self.run_import(legacy), "local:system3:Legacy")

    def test_custom_system4_launcher_with_nested_code(self):
        source = self.sd / "Wrapper"
        data = source / "Translated" / "Data"
        data.mkdir(parents=True)
        (data.parent / "ChineseLauncher.ini").write_text('CodeName = ".\\dAtA\\PATCH.CHS"\n')
        (data / "Patch.chs").write_bytes(b"code")
        self.assertEqual(self.run_import(source), "local:xsystem4:Translated")
        installed = self.library / "xsystem4/games/Translated"
        self.assertEqual((installed / "Data/Patch.chs").read_bytes(), b"code")

    def test_zip_wrapped_game_descriptors_and_zip64(self):
        class StreamingZip:
            def __init__(self, file):
                self.file = file

            def write(self, data):
                return self.file.write(data)

            def flush(self):
                return self.file.flush()

        source = self.sd / "wrapper.zip"
        payload = bytes(range(256)) * 530
        with source.open("wb") as file, zipfile.ZipFile(StreamingZip(file), "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("日本語/System40.ini", "INI")
            with archive.open("日本語/Game.ain", "w", force_zip64=True) as entry:
                entry.write(payload)
            archive.writestr("日本語/DirectX/test", "pruned")
        self.assertEqual(self.run_import(source), "local:xsystem4:日本語")
        installed = self.library / "xsystem4/games/日本語"
        self.assertEqual((installed / "Game.ain").read_bytes(), payload)
        self.assertFalse((installed / "DirectX").exists())

    def test_malformed_zip_is_not_published(self):
        source = self.sd / "bad.zip"
        for bad in ["/absolute", "Game/../escape", r"Game\..\escape", "sdmc:/new", "Game/link"]:
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("Game/System40.ini", "INI")
                archive.writestr("Game/Test.ain", "code")
                if bad.endswith("link"):
                    entry = zipfile.ZipInfo(bad)
                    entry.create_system = 3
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(entry, "/")
                else:
                    archive.writestr(bad, "invalid")
            self.run_import(source, result=1)
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("System40.ini", "CONFIG")
            archive.writestr("Test.ain", "CODE")
        source.write_bytes(source.read_bytes().replace(b"CODE", b"DOCE", 1))
        self.run_import(source, result=1)
        self.assertFalse((self.library / "xsystem4/games/Game").exists())
        self.assertFalse((self.library / "xsystem4/games/bad").exists())

    def test_iso_and_numbered_images_merge_only_companion_assets(self):
        source = self.sd / "Standalone.iso"
        files = {"System40.ini": 'CodeName="遊戯.chs"'.encode(), "遊戯.chs": b"code"}
        source.write_bytes(iso9660(files, joliet=True))
        self.assertEqual(self.run_import(source), "local:xsystem4:Standalone")
        images = self.sd / "images"
        images.mkdir()
        first = iso9660({"System40.ini": b"INI", "Rance.ain": b"code", "RanceCG.afa": b"primary"})
        second = iso9660({"rancecg.AFA": b"duplicate", "RanceSound.afa": b"companion", "Other.afa": b"skip"}, raw=True)
        (images / "Rance CD 1.iso").write_bytes(first)
        (images / "Rance CD 2.mdf").write_bytes(second)
        self.assertEqual(self.run_import(images), "local:xsystem4:Rance")
        installed = self.library / "xsystem4/games/Rance"
        self.assertEqual((installed / "RanceCG.afa").read_bytes(), b"primary")
        self.assertEqual((installed / "RanceSound.afa").read_bytes(), b"companion")
        self.assertFalse((installed / "Other.afa").exists())
        shutil.rmtree(installed)
        (images / "Unrelated Disc 1.iso").write_bytes(b"invalid image")
        self.assertEqual(self.run_import(images / "Rance CD 1.iso"), "local:xsystem4:Rance")
        self.assertEqual((installed / "RanceCG.afa").read_bytes(), b"primary")
        self.assertEqual((installed / "RanceSound.afa").read_bytes(), b"companion")
        malformed = self.sd / "short.iso"
        malformed.write_bytes(first[:-2048])
        self.run_import(malformed, result=1)

    def test_system35_disc_folders_in_zip(self):
        source = self.sd / "Game Set.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("Disc1/GAMEDATA/RanceSA.ALD", "scenario")
            archive.writestr("Disc2/GAMEDATA/RanceSB.ALD", "companion")
            archive.writestr("Disc3/GAMEDATA/OtherSA.ALD", "unrelated")
            archive.writestr("Disc3/GAMEDATA/OtherSB.ALD", "must not merge")
        self.assertEqual(self.run_import(source), "local:xsystem35:Game Set")
        installed = self.library / "xsystem35/games/Game Set"
        self.assertEqual({p.name for p in installed.iterdir()}, {"RanceSA.ALD", "RanceSB.ALD"})

    def test_import_without_directory_rename(self):
        source = self.sd / "No rename.zip"
        with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("System40.ini", 'CodeName = "Demo.ain"')
            archive.writestr("Demo.ain", "code")
            archive.writestr("nested/game.dat", "assets")
        saves = self.library / "xsystem4/saves/No rename"
        saves.mkdir(parents=True)
        (saves / "existing.dat").write_bytes(b"save")
        self.assertEqual(self.run_import(source, no_dir_rename=True), "local:xsystem4:No rename")
        target = self.library / "xsystem4/games/No rename"
        self.assertEqual((target / "nested/game.dat").read_bytes(), b"assets")
        self.assertEqual((saves / "existing.dat").read_bytes(), b"save")
        self.assertFalse((self.library / "xsystem4/.install-v1/No rename").exists())
        self.run_import(source, result=1, no_dir_rename=True)
        self.assertEqual((target / "Demo.ain").read_bytes(), b"code")

    def test_publish_failure_preserves_source_and_existing_destination(self):
        source = self.sd / "Stage"
        dest = self.sd / "New"
        source.mkdir()
        (source / "Demo.ain").write_bytes(b"code")
        (source / "invalid").symlink_to(source / "Demo.ain")
        args = [self.runner, source, dest, "--publish"]
        env = dict(os.environ, NO_DIR_RENAME="1")
        self.assertEqual(subprocess.run(args, env=env).returncode, 1)
        self.assertFalse(dest.exists())
        self.assertEqual((source / "Demo.ain").read_bytes(), b"code")
        dest.mkdir()
        (dest / "Demo.ain").write_bytes(b"existing")
        self.assertEqual(subprocess.run(args, env=env).returncode, 1)
        self.assertEqual((dest / "Demo.ain").read_bytes(), b"existing")

    def test_recovery_removes_only_unfinished_install(self):
        games = self.library / "xsystem4/games"
        incomplete = games / "Interrupted"
        incomplete.mkdir(parents=True)
        (incomplete / "part.dat").touch()
        (games / "Existing").mkdir()
        work = self.library / "xsystem4/.install-v1/Interrupted"
        work.mkdir(parents=True)
        (work / "publishing").touch()
        sav = self.library / "xsystem4/saves/Interrupted"
        sav.mkdir(parents=True)
        (sav / "save.dat").touch()
        subprocess.run([self.runner, self.library, "--recover"], check=True)
        self.assertFalse(incomplete.exists())
        self.assertFalse(work.exists())
        self.assertTrue((games / "Existing").is_dir())
        self.assertTrue((sav / "save.dat").is_file())

    def test_multilang_non_utf8_zip_macosx_xsys4rc_and_multidisc_ains(self):
        # 1. Non-UTF-8 Shift-JIS ZIP with 0x5C trail bytes ('ソ' = 83 5C, '表' = 95 5C),
        #    __MACOSX AppleDouble entries, and .xsys4rc preserved.
        import struct, zlib
        def make_raw_zip(entries):
            local_parts = []
            cd_parts = []
            offset = 0
            for raw_name, data, flags in entries:
                crc = zlib.crc32(data) & 0xffffffff
                lh = struct.pack("<IHHHHHIIIHH", 0x04034b50, 20, flags, 0, 0, 0, crc, len(data), len(data), len(raw_name), 0)
                local_parts.append(lh + raw_name + data)
                ch = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014b50, 20, 20, flags, 0, 0, 0, crc, len(data), len(data), len(raw_name), 0, 0, 0, 0, 0, offset)
                cd_parts.append(ch + raw_name)
                offset += len(lh) + len(raw_name) + len(data)
            cd = b"".join(cd_parts)
            eocd = struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, len(entries), len(entries), len(cd), offset, 0)
            return b"".join(local_parts) + cd + eocd

        sjis_zip = self.sd / "sjis_5c.zip"
        # 'ソ' (83 5C) folder, backslash separator (5C), '表.ain' (95 5C + '.ain')
        sjis_zip.write_bytes(make_raw_zip([
            (b"\x83\x5c\\System40.ini", b"codename = \x95\x5c.ain ; unquoted\n", 0),
            (b"\x83\x5c\\\x95\x5c.ain", b"code", 0),
            (b"\x83\x5c\\\x92n.ain", b"kanji_chi", 0),
            (b"\x83\x5c\\Map\xe9A.ain", b"kanji_upper", 0),
            (b"\x83\x5c\\.xsys4rc", b"font=ok", 0),
            (b"__MACOSX/._weird:name", b"appledouble", 0),
        ]))
        self.assertEqual(self.run_import(sjis_zip), "local:xsystem4:ソ")
        installed = self.library / "xsystem4/games/ソ"
        self.assertEqual((installed / "表.ain").read_bytes(), b"code")
        self.assertEqual((installed / "地.ain").read_bytes(), b"kanji_chi")
        self.assertEqual((installed / "Map顴.ain").read_bytes(), b"kanji_upper")
        self.assertEqual((installed / ".xsys4rc").read_bytes(), b"font=ok")
        self.assertFalse((installed / "__MACOSX").exists())

        # 2. Non-UTF-8 CP1252 European ZIP ('Café\Rance’s Guide.txt', 'Café\I’m Ready.txt')
        cp1252_zip = self.sd / "eu_cp1252.zip"
        cp1252_zip.write_bytes(make_raw_zip([
            (b"Caf\xe9\\System40.ini", b"codename = RanceVI.ain\n", 0),
            (b"Caf\xe9\\RanceVI.ain", b"code", 0),
            (b"Caf\xe9\\Rance\x92s Guide.txt", b"readme", 0),
            (b"Caf\xe9\\I\x92m Ready.txt", b"ready", 0),
        ]))
        self.assertEqual(self.run_import(cp1252_zip), "local:xsystem4:Café")
        installed_eu = self.library / "xsystem4/games/Café"
        self.assertEqual((installed_eu / "Rance\u2019s Guide.txt").read_bytes(), b"readme")
        self.assertEqual((installed_eu / "I\u2019m Ready.txt").read_bytes(), b"ready")

        # 3. Multi-disc System 4 with both AliceCN.ain and Rance10.ain on Disc 1 merges Rance10Sound.afa from Disc 2
        images = self.sd / "multidisc_en"
        images.mkdir()
        disc1 = iso9660({
            "System40.ini": b"codename = Rance10.ain\n",
            "AliceCN.ain": b"cn_patch",
            "Rance10.ain": b"base_code",
            "Rance10CG.afa": b"cg",
        })
        disc2 = iso9660({
            "Rance10Sound.afa": b"sound",
            "Unrelated.afa": b"skip",
        })
        (images / "Rance10 Disc 1.iso").write_bytes(disc1)
        (images / "Rance10 Disc 2.iso").write_bytes(disc2)
        self.assertEqual(self.run_import(images), "local:xsystem4:Rance10")
        installed_r10 = self.library / "xsystem4/games/Rance10"
        self.assertEqual((installed_r10 / "Rance10Sound.afa").read_bytes(), b"sound")
        self.assertFalse((installed_r10 / "Unrelated.afa").exists())

    def test_pc98_fdi_in_zip_copies_companion_font_bmp(self):
        import struct
        hdr_size = 4096
        bps = 1024
        tot_secs = 1232
        fdd_size = bps * tot_secs
        fdi = bytearray(hdr_size + fdd_size)
        struct.pack_into("<8I", fdi, 0, 0, 0x90, hdr_size, fdd_size, bps, 8, 2, 77)
        raw = bytearray(fdd_size)
        raw[0:11] = b"\xeb\x3c\x90NEC  5.0"
        struct.pack_into("<HBHBHHBH", raw, 11, bps, 1, 1, 2, 192, tot_secs, 0xFE, 2)
        fat_off = bps
        root_off = 5 * bps
        data_off = 11 * bps

        def set_fat12(c, val):
            off = fat_off + (c * 3) // 2
            cur = raw[off] | (raw[off + 1] << 8)
            cur = ((cur & 0x000F) | ((val & 0x0FFF) << 4)) if (c & 1) else ((cur & 0xF000) | (val & 0x0FFF))
            raw[off] = cur & 0xFF
            raw[off + 1] = (cur >> 8) & 0xFF

        def dir_ent(off, name8, ext3, attr, clus, size):
            raw[off:off + 8] = name8.ljust(8, b" ")
            raw[off + 8:off + 11] = ext3.ljust(3, b" ")
            raw[off + 11] = attr
            struct.pack_into("<HI", raw, off + 26, clus, size)

        adisk = struct.pack("<HH", 2, 3) + b"\x00" * 1020
        acg = b"GL3TEST" + b"\x00" * 25
        for c in (2, 3, 4, 5):
            set_fat12(c, 0xFFF)
        dir_ent(root_off, b"IO", b"SYS", 0x27, 2, 16)
        dir_ent(root_off + 32, b"FUKEI", b"", 0x10, 3, 0)
        fukei_dir = data_off + (3 - 2) * bps
        dir_ent(fukei_dir, b"ADISK", b"DAT", 0x20, 4, len(adisk))
        dir_ent(fukei_dir + 32, b"ACG", b"DAT", 0x20, 5, len(acg))
        raw[data_off + (4 - 2) * bps:data_off + (4 - 2) * bps + len(adisk)] = adisk
        raw[data_off + (5 - 2) * bps:data_off + (5 - 2) * bps + len(acg)] = acg
        fdi[hdr_size:] = raw

        font_bmp = bytearray(62 + 256 * 2048)
        font_bmp[0:2] = b"BM"
        struct.pack_into("<III", font_bmp, 2, len(font_bmp), 0, 62)
        struct.pack_into("<IiiHHII", font_bmp, 14, 40, 2048, 2048, 1, 1, 0, 256 * 2048)
        struct.pack_into("<II", font_bmp, 54, 0x00000000, 0x00FFFFFF)

        bundle = self.sd / "Fukei-san_VX.zip"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("FUKEI.fdi", bytes(fdi))
            archive.writestr("FONT.bmp", bytes(font_bmp))
            archive.writestr("dosbox.conf", "[autoexec]\n")
        self.assertEqual(self.run_import(bundle), "local:system3:FUKEI")
        installed = self.library / "system3/games/FUKEI"
        self.assertEqual((installed / "ADISK.DAT").read_bytes(), adisk)
        self.assertEqual((installed / "ACG.DAT").read_bytes(), acg)
        self.assertEqual((installed / "FONT.bmp").read_bytes(), bytes(font_bmp))
        self.assertFalse((installed / "IO.SYS").exists())

        # Direct FDI import next to FONT.bmp copies immediate sibling font without recursing elsewhere
        shutil.rmtree(installed)
        direct_dir = self.sd / "direct_fukei"
        direct_dir.mkdir()
        (direct_dir / "FUKEI.fdi").write_bytes(bytes(fdi))
        (direct_dir / "FONT.bmp").write_bytes(bytes(font_bmp))
        self.assertEqual(self.run_import(direct_dir / "FUKEI.fdi"), "local:system3:FUKEI")
        self.assertEqual((installed / "FONT.bmp").read_bytes(), bytes(font_bmp))

        # Direct numbered multi-floppy FDI set merges companion BDISK.DAT from Disk 2
        shutil.rmtree(installed)
        multi_dir = self.sd / "multi_fdi"
        multi_dir.mkdir()
        raw2 = bytearray(fdd_size)
        raw2[0:11] = b"\xeb\x3c\x90NEC  5.0"
        struct.pack_into("<HBHBHHBH", raw2, 11, bps, 1, 1, 2, 192, tot_secs, 0xFE, 2)
        off2 = fat_off + (2 * 3) // 2
        raw2[off2] = 0xFF
        raw2[off2 + 1] = 0x0F
        bdisk = b"BDISK_COMPANION_PAYLOAD"
        raw2[root_off:root_off + 8] = b"BDISK   "
        raw2[root_off + 8:root_off + 11] = b"DAT"
        raw2[root_off + 11] = 0x20
        struct.pack_into("<HI", raw2, root_off + 26, 2, len(bdisk))
        raw2[data_off:data_off + len(bdisk)] = bdisk
        fdi2 = bytearray(hdr_size + fdd_size)
        struct.pack_into("<8I", fdi2, 0, 0, 0x90, hdr_size, fdd_size, bps, 8, 2, 77)
        fdi2[hdr_size:] = raw2
        (multi_dir / "Fukei Disk 1.fdi").write_bytes(bytes(fdi))
        (multi_dir / "Fukei Disk 2.fdi").write_bytes(bytes(fdi2))
        (multi_dir / "FONT.bmp").write_bytes(bytes(font_bmp))
        self.assertEqual(self.run_import(multi_dir / "Fukei Disk 1.fdi"), "local:system3:Fukei")
        multi_installed = self.library / "system3/games/Fukei"
        self.assertEqual((multi_installed / "ADISK.DAT").read_bytes(), adisk)
        self.assertEqual((multi_installed / "BDISK.DAT").read_bytes(), bdisk)
        self.assertEqual((multi_installed / "FONT.bmp").read_bytes(), bytes(font_bmp))

        # Corrupt non-empty file with start_cluster == 0 must fail cleanly (no null fwrite)
        corrupt = bytearray(fdi)
        struct.pack_into("<H", corrupt, hdr_size + fukei_dir + 32 + 26, 0)
        corrupt_path = self.sd / "corrupt_zero_cluster.fdi"
        corrupt_path.write_bytes(bytes(corrupt))
        self.run_import(corrupt_path, result=1)

    def test_pc98_hdm_and_partitioned_hdi_import(self):
        import struct
        # 1. Raw headerless PC-98 2HD .hdm inside ZIP (Bunkasai pattern)
        bps = 1024
        tot_secs = 1232
        hdm = bytearray(bps * tot_secs)
        hdm[0:11] = b"\xeb\x1c\x90NEC 2.00"
        struct.pack_into("<HBHBHHBHHH", hdm, 11, bps, 1, 1, 2, 192, tot_secs, 0xFE, 2, 8, 2)
        fat_off = bps
        root_off = 5 * bps
        data_off = 11 * bps
        hdm[fat_off:fat_off + 3] = b"\xfe\xff\xff"

        def set_fat12(buf, foff, c, val):
            off = foff + (c * 3) // 2
            cur = buf[off] | (buf[off + 1] << 8)
            cur = ((cur & 0x000F) | ((val & 0x0FFF) << 4)) if (c & 1) else ((cur & 0xF000) | (val & 0x0FFF))
            buf[off] = cur & 0xFF
            buf[off + 1] = (cur >> 8) & 0xFF

        def dir_ent(buf, off, name8, ext3, attr, clus, size):
            buf[off:off + 8] = name8.ljust(8, b" ")
            buf[off + 8:off + 11] = ext3.ljust(3, b" ")
            buf[off + 11] = attr
            struct.pack_into("<HI", buf, off + 26, clus, size)

        adisk_b = struct.pack("<HH", 2, 3) + b"BUNKASAI" + b"\x00" * 1012
        acg_b = b"BUNKASAI_CG" + b"\x00" * 21
        for c in (2, 3, 4):
            set_fat12(hdm, fat_off, c, 0xFFF)
        dir_ent(hdm, root_off, b"COMMAND", b"COM", 0x20, 2, 16)
        dir_ent(hdm, root_off + 32, b"ADISK", b"DAT", 0x20, 3, len(adisk_b))
        dir_ent(hdm, root_off + 64, b"ACG", b"DAT", 0x20, 4, len(acg_b))
        hdm[data_off + (3 - 2) * bps:data_off + (3 - 2) * bps + len(adisk_b)] = adisk_b
        hdm[data_off + (4 - 2) * bps:data_off + (4 - 2) * bps + len(acg_b)] = acg_b

        hdm_zip = self.sd / "AbunaiBunkasai.zip"
        with zipfile.ZipFile(hdm_zip, "w") as archive:
            archive.writestr("AbunaiBunkasai.hdm", bytes(hdm))
        self.assertEqual(self.run_import(hdm_zip), "local:system3:AbunaiBunkasai")
        b_inst = self.library / "system3/games/AbunaiBunkasai"
        self.assertEqual((b_inst / "ADISK.DAT").read_bytes(), adisk_b)
        self.assertEqual((b_inst / "ACG.DAT").read_bytes(), acg_b)
        self.assertFalse((b_inst / "COMMAND.COM").exists())

        # 2. Partitioned Anex86 .hdi directly (Ningyo PC-9801 pattern)
        hdr_size = 4096
        sec_size = 512
        spt = 17
        heads = 4
        cyls = 40
        hdd_size = sec_size * spt * heads * cyls
        hdi = bytearray(hdr_size + hdd_size)
        struct.pack_into("<8I", hdi, 0, 0, 5, hdr_size, hdd_size, sec_size, spt, heads, cyls)
        pt_off = hdr_size + sec_size
        hdi[pt_off] = 0x20
        hdi[pt_off + 1] = 0x81
        hdi[pt_off + 8] = 0
        hdi[pt_off + 9] = 0
        struct.pack_into("<H", hdi, pt_off + 10, 1)
        part_off = hdr_size + (1 * heads * spt) * sec_size
        hdi[part_off:part_off + 3] = b"\xeb\x45\x90"
        struct.pack_into("<HBHBHHBH", hdi, part_off + 11, 1024, 2, 1, 2, 512, 1000, 0xF8, 4)
        p_fat = part_off + 1024
        p_root = part_off + 9 * 1024
        p_data = p_root + 512 * 32
        hdi[p_fat:p_fat + 3] = b"\xfe\xff\xff"
        adisk_n = struct.pack("<HH", 2, 3) + b"NINGYO98" + b"\x00" * 1012
        acg_n = b"NINGYO_CG" + b"\x00" * 23
        for c in (2, 3, 4):
            set_fat12(hdi, p_fat, c, 0xFFF)
        dir_ent(hdi, p_root, b"DBLSPACE", b"BIN", 0x27, 2, 32)
        dir_ent(hdi, p_root + 32, b"ADISK", b"DAT", 0x20, 3, len(adisk_n))
        dir_ent(hdi, p_root + 64, b"ACG", b"DAT", 0x20, 4, len(acg_n))
        hdi[p_data + (3 - 2) * 2048:p_data + (3 - 2) * 2048 + len(adisk_n)] = adisk_n
        hdi[p_data + (4 - 2) * 2048:p_data + (4 - 2) * 2048 + len(acg_n)] = acg_n

        hdi_path = self.sd / "NingyoTsutako.hdi"
        hdi_path.write_bytes(bytes(hdi))
        self.assertEqual(self.run_import(hdi_path), "local:system3:NingyoTsutako")
        n_inst = self.library / "system3/games/NingyoTsutako"
        self.assertEqual((n_inst / "ADISK.DAT").read_bytes(), adisk_n)
        self.assertEqual((n_inst / "ACG.DAT").read_bytes(), acg_n)
        self.assertFalse((n_inst / "DBLSPACE.BIN").exists())

        # 3. Non-FAT garbage named .hdm must fail cleanly
        bad_hdm = self.sd / "not_a_disk.hdm"
        bad_hdm.write_bytes(b"PK\x03\x04" + b"\x00" * 4092)
        self.run_import(bad_hdm, result=1)

        # 4. MBR .hdi with DOS-only primary C: + game ONLY on EBR logical drive D:,
        #    AND two unrelated multi-partition HDIs must not collide on generated "part0"/"part1" names!
        def make_mbr_ebr_hdi(adisk_payload, acg_payload):
            img = bytearray(hdr_size + 512 * 17 * 4 * 60)
            struct.pack_into("<8I", img, 0, 0, 5, hdr_size, len(img) - hdr_size, 512, 17, 4, 60)
            img[hdr_size + 510:hdr_size + 512] = b"\x55\xaa"
            # Primary 0 (DOS-only C:) at LBA 64, Extended (0x05) at LBA 1200
            img[hdr_size + 446 + 4] = 0x06
            struct.pack_into("<II", img, hdr_size + 446 + 8, 64, 1024)
            img[hdr_size + 462 + 4] = 0x05
            struct.pack_into("<II", img, hdr_size + 462 + 8, 1200, 1500)
            # EBR at LBA 1200 -> logical D: at relative LBA 64 (abs LBA 1264)
            ebr_off = hdr_size + 1200 * 512
            img[ebr_off + 510:ebr_off + 512] = b"\x55\xaa"
            img[ebr_off + 446 + 4] = 0x06
            struct.pack_into("<II", img, ebr_off + 446 + 8, 64, 1024)

            def write_fat(vol_off, adisk_p, acg_p):
                img[vol_off:vol_off + 3] = b"\xeb\x45\x90"
                struct.pack_into("<HBHBHHBH", img, vol_off + 11, 1024, 2, 1, 2, 64, 400, 0xF8, 2)
                fo = vol_off + 1024
                ro = vol_off + 5 * 1024
                do = ro + 64 * 32
                img[fo:fo + 3] = b"\xf8\xff\xff"
                if adisk_p is None:
                    set_fat12(img, fo, 2, 0xFFF)
                    dir_ent(img, ro, b"COMMAND", b"COM", 0x20, 2, 16)
                else:
                    set_fat12(img, fo, 2, 0xFFF)
                    set_fat12(img, fo, 3, 0xFFF)
                    dir_ent(img, ro, b"ADISK", b"DAT", 0x20, 2, len(adisk_p))
                    dir_ent(img, ro + 32, b"ACG", b"DAT", 0x20, 3, len(acg_p))
                    img[do:do + len(adisk_p)] = adisk_p
                    img[do + 2048:do + 2048 + len(acg_p)] = acg_p

            write_fat(hdr_size + 64 * 512, None, None)
            write_fat(hdr_size + 1264 * 512, adisk_payload, acg_payload)
            return bytes(img)

        hdi_a = self.sd / "LogicalGameA.hdi"
        hdi_b = self.sd / "LogicalGameB.hdi"
        hdi_a.write_bytes(make_mbr_ebr_hdi(adisk_b, acg_b))
        hdi_b.write_bytes(make_mbr_ebr_hdi(adisk_n, acg_n))
        self.assertEqual(self.run_import(hdi_a), "local:system3:LogicalGameA")
        self.assertEqual(self.run_import(hdi_b), "local:system3:LogicalGameB")
        self.assertEqual((self.library / "system3/games/LogicalGameA/ACG.DAT").read_bytes(), acg_b)
        self.assertEqual((self.library / "system3/games/LogicalGameB/ACG.DAT").read_bytes(), acg_n)
