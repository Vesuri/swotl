# Release pipeline — rules

Converged sibling pipeline plus SWOTL's use (`SWOTL:` rows). Provenance: `Sl` Slicks, `Ve` Vette, `Rv` Revs, `Po` Pokeri (newest:
0.91, commit 60cf93f), `RoF` Rescue on Fractalus, `SDK` `~/.local/share/amiga/WHDLoad`
(`Install Template/Xxx Install`). Slave design: [whdload.md](whdload.md).

## Hard rule: no copyrighted bytes

- SWOTL data, manual, ROMs, RTBs, Kickstart, WHDLoad, Installer, SetPatch never in repo or archive (AGENTS.md, Sl, Po).
- Packager uses an explicit **file allowlist**, never a directory sweep (Sl, Po).
- Packager refuses any member whose SHA-256 is in the originals table; checker repeats it independently (Sl, Po).
- Rv: scans every member for any 256-byte block of the original engine → refuse. Stronger than whole-file hash; use for any exe that could embed original tables (Rv).
- Checker also rejects extension patterns of user/original files (`.cfg`, `.dat`, saves, keys) (Po).
- Private keys/saves read only at test runtime; never in source, generated headers, logs, package (Sl registration-support).
- SWOTL: `release/originals.sha256` (560 hashes: DOS ACC install, `ref/`, CLASSICS volumes, local images, TFH `sfx.rsc`), written and checked by `tools/originals.py`. The checker also scans every member for any 64-byte block of `ref/` SWOTL.EXE and the OVLs, forward and reversed: none in the 0.90 exe (2026-10-24).

## Version

- `VERSION` file (e.g. `0.90`) is the source; archive `dist/<Name>-$(cat VERSION).lha` (Sl).
- Literal version+date in: game `$VER`, slave `slv_info` + `$VER`, install helper `$VER`, `Install` `; $VER: Install x.yy (dd.mm.yyyy)`, ReadMe History (Sl, RoF §5).
- Checker asserts all of them match `VERSION` and date; no build-time date stamping → reproducible (Sl, Po, RoF §5).
- First public = 0.90; earlier numbers internal only (Po, Sl).

## Local executable

`make amiga-release` builds the release image in `build/amiga-release`
(`RELEASE=1`, `-DSWOTL_RELEASE`): Shell template `TFH/S,ANALOGJOYSTICK/S,OCS/S` and
the same three tool types; the diagnostic MUSIC, BENCH and KEYS are refused. It
writes `amiga/out/SWotL-release.exe` with the installed converter's
`elf2hunk input.elf output.exe -s` and verifies no symbol/debug records remain
and every loadable record matches `build/amiga-release/out/SWotL.exe`,
including relocations and allocation headers. The diagnostic executable and
ELF (`amiga/out/SWotL.*`) remain for fixtures and perf; the WHDLoad
Campaign/Tour test slaves (KEYS scripts) load its stripped copy
`amiga/out/SWotL-diag.exe`. `make smoke-release` boots the
release artifact with the smoke fixture and its own ELF, without MUSIC;
`make test-amiga-workbench` checks its arguments. The slave
([whdload.md](whdload.md)) loads this stripped executable as `data/SWotL`.

## Make targets

SWOTL: `make install-data`, `make test-install-data`, `make release` (refuses a
tree with uncommitted tracked changes; `amiga-release whdload install-data`,
`tools/originals.py --check`, `tools/package_release.py`, `tools/check_release.py`
→ `dist/SWotL-$(cat VERSION).lha`, `dist/SWotL-$(cat VERSION)-whdload.lha` and
`dist/SWotL`), `make release-check`, `make github-release` (tagged HEAD: full archive
and `SWotL`, notes = newest ReadMe entry), `make test-release-installer`, `make
test-release-workbench` (the installed `SWotL.info` from Workbench).

SWOTL archives (RoF pattern): the full one (GitHub) holds `SWotL`; the whdload.de one
leaves it out and `Install` asks for it (askfile, default the install drawer).
`Install` takes `SWotL` beside it if Installer's `getversion` (its `$VER:`, version × 65536
+ revision) equals `#exe-version.#exe-revision`, else asks again; the checker
asserts both fields equal `VERSION`. GitHub assets: full archive and `SWotL`, not the
whdload.de archive. Sibling shape:

| Target | Does | Prov |
|---|---|---|
| `make dist` (alias `release`) | clean Amiga rebuild → helper → slave → `elf2hunk -s` stripped exe → `package_release.py` → `check_release.py`. Refuses to overwrite existing archive. `RELEASE_DIR` overrides output | Sl |
| `make release-check` | host oracle checks + helper tests + **two clean builds, `cmp` stripped exes** + scratch package audit in `build/release-check/` | Sl |
| no diagnostic builds packaged | clean-rebuild with default options before `dist`; SHADOW/profile/probe builds never shipped | Sl, Po |
| loop unrolling off in release, no symbol/debug hunks, no diagnostic markers | release code audit | Po, Rv |

## LHA packaging

- Archive with AmigaXDev `amigaxdev.release`: LHa for UNIX (`LHA` override, else the shared build; Homebrew `lhasa` extracts only), level-0 headers it owns, sorted members after the drawer icon, fixed DOS stamp, refusal of originals and of an existing archive; `tools/package_release.py` keeps only the file map (Po).
- LH5 only, fail rather than fall back to LH0 (Ve).
- Checker decodes each member independently with Lhasa, verifies header+payload CRC, exact member set, HUNK magic `000003f3`, icon magic, slave `WHDLOADS` header and memory/flag/quit-key bytes, byte identity with build outputs (Sl, Po).
- Record per release: archive size + SHA-256 of archive, exe, slave, helper (Sl).
- SWOTL 0.90 (28.10.2026, built from `5e19e33`): `SWotL-0.90.lha` 542,634 bytes, SHA-256
  `42cb14f08684aa2ef0e2781423c48c36f3066811c1d5d95f14ed0cee4ad6ed9d`; exe
  `9c679f6ac2b4fdf551768e57c4960e94c45adc2934d5a91f49132ea015cd60a3`; slave
  `12dc9af60a1e79d80ec2a797613de269ea61b3ce8c89aee643145afe300d54d3`; helper
  `04407c8ff4276a63913f99a96d50c243a0827e37d04e56043dcca7942081efee`.
- SWOTL 1.1 (07.11.2026, built from `8c257c4`; replaces the unpublished 06.11.2026 build of
  `0c4f520`): `SWotL-1.1.lha` 578,670 bytes, SHA-256
  `3a9d259d7cb7903e3cf82fc190d15f123e982f1c0477814d57bf15baca3ef885`; `SWotL-1.1-whdload.lha`
  37,955 bytes, `5dd4cc1ce97e925c307490d908ae4dc3af27f782184a5e6bad55316a7ed804fc`; exe
  `24c9f7e6691f95377e9c7043d872f3c31dad29db9d24bd59f7c65976cd99f4cd` (1,454,100 bytes); slaves
  `SWotL.slave` `2f5a9fc4d22abe06363988caa95fb620c493fd8f46098a5b7ba19864fa059a0e`,
  `SWotL512K.slave` `f77814ecb2ef82c50709ac22147f8a0425cf2302886da176039dabfd1fb1df05`; helper
  `3c3811cf49357e89c545cd809995de04ae1242d1943169d4922f38257f8f5887`. Audits: `make release`
  twice from clean (byte-identical), `make gates` (c52 host run alone with a 14,400 s wall budget:
  other jobs saturated the Mac), `test-host-ega`, `test-amiga-replay-ega-plant`,
  `test-irq-stress`, `test-whdload` plus `a3000`, `a500+-020`, `a500-020` (512K slave, TFH and
  silent), `--ocs`, `a1200-040`, `smoke-release`, `test-amiga-workbench`, `test-install-data`,
  `test-release-installer`. Bench (tools/ab_runs.py, 5 interleaved runs per arm) vs `0c4f520`:
  69,261 → 69,308 (+0.068 %; spans 69,253–69,264 and 69,306–69,311), RAM hash `421afae9…34ba`
  in all 10; within D8’s noise rule (flyby `present` −3.2 %, F10).
- SWOTL 1.2 (11.11.2026, built from `bcddc95`): `SWotL-1.2.lha` 579,625 bytes, SHA-256
  `6496f29a46ab96e688ab1d5f5b264090b93209273b5458e3b1c4efdef66c5983`; `SWotL-1.2-whdload.lha`
  38,503 bytes, `be42aa82485609f289f686f90726e1d00bb11329df4814966e65ce2eff7919b6`; exe
  `d8051a62454f16e690631bafde93629732eb670055624a76f30ef7e195f442ad` (1,454,572 bytes); slaves
  `SWotL.slave` `95ea92800090d344620d957fb3496b27d72106acf208454cbfbacab864bf26a5`,
  `SWotL512K.slave` `4931cefc01bf95c73200b7e491526f143629edf63e46c874877af53eb46eb0f5`; helper
  `c64224cda172eca931d6f9c2d288abad3f4be817b96c12100d634c36f9f502cc`. Audits: `make release`
  twice from clean (byte-identical), `test-whdload` (21 runs), `test-release-installer`,
  `test-amiga-workbench`, `smoke-release`, `test-install-data`; code since 1.1 is the start-up
  reads of `3a3ecc8` (its own gates there); no `make gates` or bench (translator unchanged).
  One `a3000` suite run showed host exec alert `0100000F` (open-work 47); 18 repeats clean.
- SWOTL 1.3 (01.12.2026, built from `dbbd122`): `SWotL-1.3.lha` 581,470 bytes, SHA-256
  `8e01253f667f308986897e9fed4da5b24486a04afba32522406334d05b71a9fd`; `SWotL-1.3-whdload.lha`
  38,627 bytes, `d52df341ab13854bffdcc84313a2ce5af023534d783d7937f266863ff5d7c6a1`; exe
  `3fe6769e111e3badbe39c440abf7bf3b633556ee16f915b1e40c8d5f3739ae09` (1,457,392 bytes); slaves
  `SWotL.slave` `a571896d6d25c00fd5d20d1941ca3bf66e7d05ebac38717b140f3911753da3ce`,
  `SWotL512K.slave` `2a9db761b7f9463158976e8577cc84b522aefa1be9eee841591bbe31c1e49b9d`; helper
  `f8e4c853513047d38ddf02741e53103af72956975852499874a56a7f03fb4460`. Code since 1.2: F11's
  copy-free C2P (`6535dac`, its gates there) and `b6fbf17` (FM output byte-identical). Audits:
  `make release`, `smoke-release`, `test-install-data`, `test-release-installer`,
  `test-amiga-workbench`, `test-whdload` (21 runs, no alert); a second `make release` after
  removing `build/amiga-release`, `build/whdload`, `build/install-data` and the 1.3 files of
  `dist/`: both archives and the exe byte-identical (SWOTL's `release-check` only reruns the
  checker).
- SWOTL 1.4 (03.12.2026, built from `5e04a16`): `SWotL-1.4.lha` 583,141 bytes, SHA-256
  `845949bc4e377a50537b60e77b09ee99fd2a4452e43b20311f56ce834d1d172a`; `SWotL-1.4-whdload.lha`
  39,210 bytes, `4fa353b8ea723a159e61e8d506b07e953fef922f9f9f745e3cb3f7118d3b35ec`; exe
  `40cf6f5df1f8efb5ecfc9e74a2f010741da163592699cf44e89c70e17292917a` (1,459,708 bytes); slaves
  `SWotL.slave` `d3fd8a0c7ee9f3241b541fd48f3a341201e5b8ad52a0e8272eb4316863274a6c`,
  `SWotL512K.slave` `2ad1af43eff4dfb1fb8079d4c6115957b454bb049e5435ff74c9d4d2e0c7f787`; helper
  `24bff59cc4982cf27151405d17e196524ada9ff5aa8024f8258a38a2deb5c442`. Code since 1.3: sound
  through disk I/O and the read-ahead (`637e15d`), port 2's pin 9 (`bde5533`), the rename
  (`504613d`) and the three icons (`0693364`), each with its gates there. Audits: `make
  release`, `smoke-release`, `test-install-data`, `test-amiga-workbench`,
  `test-release-installer`, `test-release-workbench`, `test-whdload` (21 runs, no alert); a
  second `make release` from clean `build/amiga-release`, `build/whdload`,
  `build/install-data` and `dist/`: both archives and the exe byte-identical.
- SWOTL 1.5 (04.12.2026, built from `5598c29`): `SWotL-1.5.lha` 583,217 bytes, SHA-256
  `3407611192aa72b2f7ab500ed106e4281923bc6077efee77992013fb5ddae61d`; `SWotL-1.5-whdload.lha`
  39,266 bytes, `5744328b47458c4427deac263935d58c1b3d0ad6530ac4244b85edba5ba9e637`; exe
  `f45d6dfca59197c9d338e4d60c03404f6d9c90f2de6067099cd77c41f58fde93` (1,459,776 bytes); slaves
  `SWotL.slave` `e3038964444bb926162baa6e0146f4133775970f7a2f54546ac7c70b3f6fac10`,
  `SWotL512K.slave` `607357a0418c5c5ba213564bfdc48c89b309a0e9a9ea12a42c9cbd046b31b7fa`; helper
  `0a00eefe2610540d39c3639dc5e6b707990841179e84f32c764b07506d36b5db`. Code since 1.4: the
  palette after its pending rows (`e24c11f`, gates there; user checked on screen). Audits
  (validation scope): `make release`, `smoke-release`, `test-release-installer`,
  `test_whdload.py --mode run` and `--ocs`; `make github-release`'s `release-check`.
- SWOTL 1.6 (08.12.2026, built from `bd08ebc`): `SWotL-1.6.lha` 584,007 bytes, SHA-256
  `73a37ae71c3a666545b4ce99bbdeb3b2fab95ebd5ab1439e9cfb875487c074ea`; `SWotL-1.6-whdload.lha`
  39,322 bytes, `b5e7c8c2f2b318c911a470c7e7a41f46de0b0cda29d0e79ce458e53976ae1d32`; exe
  `76ae3f6be266a2d5a2da32348b8fc842b4b6d28370fdb2b3fd883027be0b6e0c` (1,460,776 bytes); slaves
  `SWotL.slave` `bd74691257e51da12a9200444a73a87890536022fe80db5854c7347fd7661dfc`,
  `SWotL512K.slave` `cdad92d12d7fe0ee52babe250eded69a1f87ed2883e4bde2f63bb168547ce8cd`; helper
  `4ec68dfcb08b74c621638c735d3f373cf6ab6f36215c960df9e6813aa22c9ec1`. Code since 1.5: FM notes
  on their tick (`b70b2b8`, gates there; user checked by ear); the shared translator
  (`4c19b61`, identical generated output). Audits (validation scope): `make release`,
  `smoke-release`, `test-release-installer`, `test_whdload.py --mode run` and `--ocs`; `make
  github-release`'s `release-check`.
- SWOTL 1.7 (11.12.2026, built from `3c6aee1`): `SWotL-1.7.lha` 597,700 bytes, SHA-256
  `7df73759138d0eeab24a61c2fbd600a38fb9cb8d7ce12126c621051281e590f1`; `SWotL-1.7-whdload.lha`
  39,384 bytes, `ca80c28b85130a0ff50081470b9a2d1733b6d75af0b64186143fb399dc79a288`; exe
  `cf867c3b4d774c24f82a8b90b6977cb93f3db3dee56fa573b9856c3ba62d1d19` (1,484,592 bytes); slaves
  `SWotL.slave` `ce9fb16824163b50490cb86021268afb85f230b09bbc48ae16a4bbd294607249`,
  `SWotL512K.slave` `2b29f335f4877bdd0fa5e340ee5d0ebc31b59eb970dbe820ac5360302b0a7de3`; helper
  `1b592b853217e2456aacfa4ad26534bd23a5b479dc5d713604d7beab34952e7b`. Code since 1.6:
  AmigaXDev's shared FM audio (`ededdcc` .. `509f123`, AmigaXDev 2e92835; gates there; user
  approved by ear in AmigaXDev); slaves' Fast `$450000` (`cebc503`: EGA effects fit again);
  first-start effect render 1,137 fields (accepted; WHDLoad run test default 6000 fields).
  Audits (validation scope): `make release`, `smoke-release`, `test-release-installer`,
  `test_whdload.py --mode run` and `--ocs`; WHDLoad on A1200/68030 MMU, A3000, A500+ at
  `$450000` (`cebc503`); `make github-release`'s `release-check`.
- SWOTL 1.8 (15.12.2026, built from `68bc9e9`): `SWotL-1.8.lha` 598,514 bytes, SHA-256
  `216379b7584d9c76f593cb007e9fc1b71f94896fc4cbb78d60b36769fc840ec2`; `SWotL-1.8-whdload.lha`
  39,440 bytes, `859ff59c930a5d2d39b0bd03d2d5cf5720f7b4ca4e85de047dd8ef7b71f44524`; exe
  `b8b2f541fc6b837497cb12516373dc5528f76ac3d2d891f22c0dd4b5d5758df9` (1,485,108 bytes); slaves
  `SWotL.slave` `0fc2429bdcef6aec7189dfd2646c6cb52aef19a8916dc88cd2515f847b09b4af`,
  `SWotL512K.slave` `735f3f658cbfe45b58139a2ac8a7328924c5d93c257148037fa15d763dafadd8`; helper
  `3fe91a83251fd2121243f8d897c61c785c66aa50e841c5b94334afa837934b84`. Code since 1.7:
  AmigaXDev's FM voice selection, noise hits and fresh melody notes (`1168410`, `26a5d81`,
  `5996810`; AmigaXDev 51bce7a, 22053db, 66dbcf8; user approved by ear in AmigaXDev); flight
  265.2 ms a frame (264.4 at 51bce7a; user took the cost 2026-12-15); executables through
  AmigaXDev's pinned elf2hunk-fixed (`a2c37b4`, `0c550e5`: deterministic); translator resyncs
  with identical generated output (`642087d`, `f3a6f87`). Audits (validation scope): `make
  release`, `smoke-release`, `test-release-installer`, `test_whdload.py --mode run` and
  `--ocs`; `make github-release`'s `release-check`.

## Package layout (converged)

```text
<Name> Install.info            drawer icon (template drawer)
<Name> Install/
  <Name>                       native exe (stripped)
  <Name>.slave
  <Name>.inf                   game icon template → installed as <Name>.info
  <Name>InstallData            optional extraction/validation helper
  Install, Install.info
  ReadMe, ReadMe.info          MultiView default tool
  <license>.txt                only for third-party helper code
```

Installed: `<Name>/{<Name>.slave, <Name>.info, ReadMe, ReadMe.info, data/{<Name>, originals…, saves}}`; `slv_CurrentDir = "data"` (Sl, Ve, Po).
SWOTL: three icons from the same `SWotL.inf` (owner 2026-12-03; X-Wing 7b3ab9d, Wing Commander 2 c520443): `SWotL.info` starts the program directly (default tool `data/SWotL`, tool type `TFH` with TFH sound, 16 KiB stack; the program makes the tool file's drawer current and reads the project icon's tool types), `SWotL (WHDLoad).info` and `SWotL512K (WHDLoad).info` (512 KB Chip, `SWotL512K.slave`, ecs-plan D6) start the slaves with PreLoad and Custom1; an update deletes an earlier install's `SWotL512K.info`. `test_release_installer.py` checks all three; `make test-release-workbench` starts the installed `SWotL.info` from Workbench 2.04 (68030, 8 MiB Fast) to m1b-logo's label.
Credits live in ReadMe, no separate CREDITS file (Sl).

## Icons

- Icons kept as base64 text (`release/icons/*.b64`) + `README.md` provenance: drawer from WHDLoad template, Install/game/ReadMe icons from released RoF archive (Sl, Po, Ve).
- Packager edits only the length-prefixed `APPNAME` field — fix the 4-byte BE length too (`amigaxdev.release.installer_icon`; Sl, RoF §4).
- Install icon: default tool Installer, `MINUSER` (Sl keeps `AVERAGE`; Po requires Intermediate; RoF used `NOVICE`), `LOG=FALSE`, `PRETEND=FALSE`; no stale `SCRIPT` (Sl, Po, RoF).
- Installer sets game icon: `setdefaulttool "WHDLoad"`, `Slave=<Name>.slave`, `PreLoad`, `setstack` (Sl 16384, Po 10240), `noposition` (Sl, Po).

## ReadMe

- Plain text, template warranty block first, then sections: Requirements, Installation, (First run), Playing and quitting, Controls, History, Contact, Credits, helper licence (Sl, Po).
- State: data not included and where the user gets it; WHDLoad 17+, Installer 43+, Kickstart 3.1 + RTB names, CPU/chipset; quit key vs saving exit (Sl, Po).
- Checker asserts section headings, History entry and project URL (Sl).
- Copied into installed drawer with icon (`copyfiles … (infos)`) (Sl, Po).

## Installer script (Pokeri 0.91 = newest)

| Rule | Prov |
|---|---|
| Abort if `@installer-version < 43*65536` | Sl, Po |
| `(welcome)`; `#source = (pathonly @icon)`; `@execute-dir #source` | Sl, Po |
| Show ReadMe before questions: `run SYS:Utilities/MultiView`, on nonzero fall back to `More` | Po, RoF/SDK template |
| `cd SYS:\nWhich WHDLoad` — abort with whdload.de pointer if missing | Sl, Po, RoF §4 |
| Soft warning if no Kickstart 3.1 + `.RTB` in `Devs:Kickstarts` or `WHDCOMMON:` (three supported names) | Sl, Po |
| Default destination from `getenv WHDLInstPath`; after `askdir`, `setenv WHDLInstPath` + `copy ENV:WHDLInstPath ENVARC:` | Po, SDK template |
| `openwbobject #dest` only if `@installer-version >= 44*65536+10`; Installer 43 skips it | Po, SDK template |
| Existing drawer: Remove/Keep, default Keep; Keep updates program files, preserves saves | Po, Ve |
| Originals present → Use existing / Replace (older: Reinstall / Use existing), default Use existing, skips source questions | Sl, Po, Ve, Rv |
| Extract/validate into unique staging drawer; copy to `data/` only on success; failure leaves install untouched | Sl, Ve |
| Never recursively delete user drawers holding saves/keys; retire obsolete launch files explicitly | Sl |
| Pre-create fixed-size save slots; refuse wrong-sized existing saves | Po |
| Keep template variable names; `@app-name` = title, `#prefix` = file name; drop RawDIC/Patcher/DIC checks | RoF §4 |
| Template file is ISO-8859-1: preserve encoding when editing | RoF §4, SDK |

## Installer testing traps

- Drive real Installer 43.3 in FS-UAE with scripted answers; log every `message` (Rv, Po, Sl).
- Boot without `ENV:`/`ENVARC:` hangs on "insert volume ENV:" at first `getenv` (Rv).
- `textfile` fails if the file exists → requester hang; unique file per logged form (Rv).
- Noninteractive viewer stand-ins exercise MultiView success / More fallback; fixture checks WHDLInstPath persistence; Installer 43 must skip `openwbobject` (Po testing.md).
- Sabotage check: old script must fail the new scenarios (Rv).
- Requester wording/layout still needs a manual pass (Rv).
- Final gate: one manual FS-UAE install + play + quit on stock target, standalone and WHDLoad, PRELOAD on/off (Sl).

## Installing the user's original data

Sibling patterns:

| Pattern | Validation | Prov |
|---|---|---|
| Publisher archive (ZIP) → bundled C helper extracts allowlisted files | SHA-256 of whole archive, per-file CRC, bounded buffers, no whole-archive alloc | Sl |
| Third-party archive (StuffIt/NDIF/HFS) → helper extracts two forks | exact size + SHA-256 per file | Ve |
| Source drawer of unpacked files → plain copy | presence + exact size | Po |
| Disc image → plain copy | exact size | Rv |

Common: helper writes to staging, removes own partial outputs, rejects existing different files; exe validates originals and returns 20 with a DOS error before display takeover (Ve, Sl, RoF §1).

**SWOTL: Air Combat Classics floppies only**

- Source: the three 1.44 MB PC floppies of Air Combat Classics (LucasArts 1993; SWOTL 2.2, BattleHawks 1942, Their Finest Hour). Their SWOTL.EXE and OVLs equal `ref/`. v1.2 floppies and the 1.x zip run other code (differing EXE, OVLs, 13 data files; 301 files fewer) and are refused. `ref/` is a repack: `_` for `-` in MIS names, missions in `CM/`, three patched files; the ACC tree is canonical.
- Input: drawer with `Disk1-3.img` (FAT12; `.ima` also) or `CLASSICS.001-003`. Sizes 1,251,008 / 1,457,152 / 481,082; SHA-256 pinned in `tools/install-data/install.c` and `release/originals.sha256`.
- Archive (INSTALIT): one PKWARE DCL implode stream per file (zlib contrib `blast`). Logical stream = CLASSICS.001[:1,204,461] + 002 + 003; the catalog (`\x05[PVM]`, 46,547 B, 808 records) occupies the rest of 001 from 1,204,461.
- Record (55 B, first at catalog+6): `0x1c`; +1 LE32 offset in start disk; `0xf0`; +6 name (13); +19 attr; +20 compressed size (spans volume splits); +24 DOS date/time; +28 CRC-32; +32 start disk; +35 size; +39 LE16 product (1 SWOTL, 2 BH1942, 3 TFH/BoB 1940); +51 LE16 directory (1 root, 2 AC, 3 CP, 4 FE, 5 FX, 6 MIS). Start offset = in-disk offset + 1,204,461 for disk 2, + 1,457,152 more for disk 3.
- SWOTL: 542 records; 536 installed (INSTALL.EXE, INSTALL2.BAT, READ.ME skipped, and RTSTANDY.OVL, SFXA.OVL, SFX.SFX, which the port never opens), otherwise equal to the drawer the DOS ACC INSTALL.EXE writes (DOSBox, 2026-10-24). Install deletes those three from an install it keeps or replaces. RTSEGA.OVL (the OCS/ECS version) is installed since 1.1; an install without it (1.0 and older) is told and gets its game files again from the disks instead of the Use existing question.
- Helper `SWotLInstallData` (`tools/install-data/`): volume SHA-256 first, per-file size and CRC-32, new destination only, removes its own files on failure or Ctrl-C. Installer runs it into `SWotL/InstallStaging`, then copies into `data/`; Replace overwrites only archive files (pilots, films, missions survive).
- TFH mode: Installer asks for the user's Amiga TFH `sfx.rsc` (`TheirFinestHour/data/sfx.rsc`, 108,002 B, SHA-256 pinned); the helper checks and stages it; the game icon gets `Custom1=1` ([sound-plan.md](sound-plan.md)).
- Tests: `tools/install-data/test_install.py` (host helper vs the DOS install; damaged/missing disks, refusal, cancel, sfx), `tools/test_release_installer.py` (Installer 43 + Amiga helper in FS-UAE: fresh, tfh, keep, update (a 1.0 install without RTSEGA.OVL), replace, remove, bad-disks, bad-sfx, no-exe, wrong-exe; both slaves and icons; `INSTALL_SCRIPT` sabotage override; `--archive` installs from a release LHA, `--keep` keeps the drawer). `tools/pack_preinstalled.py` packs a kept drawer as a local-only preinstalled LHA (holds game data; never shared); `tools/test_whdload.py --installed DIR [--setup a1200-040]` runs it unchanged.

## Credits (ReadMe)

- Original game: authors/publisher; Amiga port: Vesa Halttunen (Vesuri) (Sl).
- WHDLoad kick31/kickfs framework: WHDLoad SDK (public domain) (Sl).
- Reused components: dA JoRMaS display framework, Kalms C2P (public domain), puff (zlib licence text shipped beside helper) (Sl).
- Contact: project GitHub URL; whdload.de / Aminet pointers (Sl).
- SWOTL: Lucasfilm Games / Totally Games; WHDLoad kickemu; AmigaXDev install helpers (LGPL, `LICENSE.LGPL.txt`) and blast (zlib, `blast-license.txt`) shipped beside the helper.
