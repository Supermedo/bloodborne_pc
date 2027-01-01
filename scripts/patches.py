"""Compile selected shadPS4/GoldHEN XML patches into out/patches.bin for the loader.

Patch addresses are PS4 virtual addresses (eboot base 0x400000); the loader's
image places eboot vaddr 0 at image offset 0. Only literal writes are supported
(bytes, bytes16/32/64, float32/64, utf8, utf16); pattern ("mask") patches are rejected.
"""
import argparse
import functools
import hashlib
import json
import os
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

EBOOT_BASE=0x400000
# BB_FPS presets: patch names from patches/Bloodborne.xml (app version 01.09).
FPS_PRESETS={'30':[],'60':['60 FPS++'],'90':['90 FPS++'],'uncap':['Uncap FPS++']}
# Fixes applied with every preset. The game's two per-frame render heaps (256 KiB each,
# mov edx,0x40000 at guest offsets 0x2195c09/0x2195c46) run out in a busy frame; the pool at
# 0xe45560 then returns NULL and the caller copies into it (memcpy at guest offset 0x21d5b40).
# The notes in the file say what the others are for.
FIXES=['Larger Frame Heaps','More Render Commands','NPC Talk Crash Fix','Laurence Cutscene Hang Fix',
       'Black Clear Colour']
# Upscaler presets (bbport.ini "preset", the in-game menu): output / render size ratio. The game
# then renders at 1920x1080 / ratio and the port's temporal upscaler restores the output size.
OUTPUT_SIZE=(1920,1080)
PRESET_SCALES=[1.0,1.5,1.7,2.0,3.0]
# The community patch changes two independent consumers: the game render/window setup
# and the UI movie viewport. Keep the latter at native size so glyph rasterisation and
# vector tessellation do not inherit the scene's FSR resolution.
RESOLUTION_TEMPLATE='Resolution Patch 1280x720 (16:9)'
# Outputs wider than 16:9: Kyo's 21:9 patch widens the camera's aspect ratio, the HUD canvas
# (1080 high, wider), the HUD projection and the screen-to-HUD mapping of the lock-on and HP-bar
# markers; ultrawide_writes recomputes those values for the output's own aspect ratio.
ULTRAWIDE_TEMPLATE='Resolution Patch 2560x1080 (21:9)'
ULTRAWIDE_CANVAS=2560 # the HUD canvas width written by ULTRAWIDE_TEMPLATE
CAMERA_ASPECT=0x0183A35D-EBOOT_BASE
HUD_PROJECTION_WIDTH=0x04D26EA4-EBOOT_BASE
MARKER_BIAS=(0x04CF9A10-EBOOT_BASE,0x04CF9A70-EBOOT_BASE,0x04CF9AE0-EBOOT_BASE)
# Effect switches (bbport.ini, in-game menu, launcher): key -> (patch when the key is 0, patch
# when it is 1). The game reads these at start; a change applies after a restart.
EFFECTS={
    'effect_chromatic_aberration':('Disable Chromatic Aberration',None),
    'effect_dof':('Disable DoF',None),
    'effect_motion_blur':('Disable Motion Blur (perf increase)',None),
    'effect_ssao':('Disable SSAO',None),
    'effect_game_aa':('Disable AA',None),
    'effect_dynamic_shadows':('Disable Dynamic Light Shadows (perf increase)',None),
    'effect_ssr':(None,'Enable Screen Space Reflections (READ NOTE)'),
    'skip_intro':(None,'Skip Intro'),
    'debug_camera':(None,'Restore Debug Camera'),
    'debug_menu':(None,'Restore Debug Menu (READ NOTES)'),
    # Cheats and gameplay tweaks (launcher "Cheats" page).
    'cheat_no_death':(None,'Player No Dead (Read note)'),
    'cheat_stealth':(None,'Player Stealth (Read note)'),
    'cheat_silent':(None,'Player Silent (Read note)'),
    'cheat_rally_no_decay':(None,'No Rally Decay'),
    'cheat_enemy_control':(None,'Enemy Control'),
    'tweak_no_rally':(None,'Disable Rally (HP Regain)'),
    'tweak_camera_distance':(None,'Increased camera distance'),
    'tweak_no_camera_rotation':(None,'Disable Camera Auto Rotation via Movement'),
    'tweak_easy_run':(None,'Sensitive Analog Input (easier to run)'),
    'tweak_ragdoll':(None,'DS1-like physics'),
    'tweak_circle_confirm':(None,'Circle Confirm (Japanese/Asian button layout)'),
}
# model_lod: -2 highest, 0 the game's, 1 lower, 2 lowest.
MODEL_LOD={'-2':'Model LOD -2 (Highest)','1':'Model LOD 1 (Lower)','2':'Model LOD 2 (Lowest)'}


def game_app_version(game):
    """APP_VER of the game folder's param.sfo ("01.09"), or None when it cannot be read.
    Game of the Year discs (CUSA03173) ship the 1.09 code with APP_VER 01.00: a game whose
    eboot.bin has the 1.09 bytes of a patch group (eboot_is_109) is 01.09 whatever its param.sfo says."""
    try:
        from prepare import sfo, system_folder
        version=sfo((system_folder(game) / 'param.sfo').read_bytes()).get('APP_VER')
    except (OSError, ValueError, ImportError):
        return None
    if version!='01.09':
        eboot=Path(game).resolve()/'eboot.bin'
        try:
            stat=eboot.stat()
        except OSError:
            return version
        # Keyed on size and time too: the launcher stays open while eboot.bin is replaced.
        if eboot_is_109(str(eboot),stat.st_size,stat.st_mtime_ns):
            return '01.09'
    return version


@functools.lru_cache(maxsize=None)
def eboot_is_109(path,_size=None,_mtime=None):
    try:
        from prepare import parse_self
        elf=bytes(parse_self(Path(path).read_bytes())[0])
        # Any group with its 1.09 bytes is the 1.09 code: as for APP_VER 01.09, only those groups are patched.
        return bool(matching_groups_of(lambda start,end: eboot_bytes(elf,start,end),'01.09'))
    except (OSError, ValueError, KeyError, IndexError, TypeError, struct.error, ET.ParseError, ImportError):
        return False


DEBUG_MENU='Restore Debug Menu (READ NOTES)'


def validate_patch_requirements(names, game):
    if 'Restore Debug Camera' in names and 'Enemy Control' in names:
        raise ValueError('Restore Debug Camera conflicts with Enemy Control; enable only one')
    if DEBUG_MENU in names:
        font = game / 'dvdroot_ps4/font'
        missing = [name for name in ('DbgFont14h.ccm', 'DbgFont14h.tpf')
                   if not (font / name).is_file() or (font / name).stat().st_size == 0]
        if missing:
            # `game` may be the mods' merged view (a temporary folder): name the game's folder.
            raise ValueError('Debug menu needs its font files, missing or empty: '
                             f'{", ".join("dvdroot_ps4/font/" + n for n in missing)}. Put them in the '
                             'game folder or a mod (https://www.nexusmods.com/bloodborne/mods/253), '
                             'or turn the debug menu off')


# Fair play: cheats and the developer's debug features change the game for the other players, so they run offline
# only. Decided here, on the final list (bbport.ini, the launcher's BB_PATCHES), because every start passes this
# script: the launcher's Play, Steam and shortcut starts, the in-game "Apply and restart" (it keeps BB_ONLINE) and
# BBSC's own scripts. Players went online with them on (2026-11-02). Comfort and view tweaks stay allowed.
OFFLINE_ONLY=('Player No Dead (Read note)','Player Stealth (Read note)','Player Silent (Read note)','No Rally Decay',
              'Enemy Control','Restore Debug Camera',DEBUG_MENU)


def online():
    """The game goes online this start: the launcher's BB_ONLINE (inherited by the in-game restart), or seamless
    co-op, which is always played with others (BBSC's bbsc-launch.exe is the game program, also from BBSC's own
    scripts that set no BB_ONLINE; run.py's seamless_coop)."""
    return (os.environ.get('BB_ONLINE')=='1'
            or Path(os.environ.get('BB_PROBE','')).name.lower()=='bbsc-launch.exe')


def fair_play(names, playing_online):
    """(the patches that apply, those left out): online, OFFLINE_ONLY ones are left out."""
    if not playing_online:
        return list(names),[]
    return [n for n in names if n not in OFFLINE_ONLY],[n for n in names if n in OFFLINE_ONLY]


def effect_patches(settings):
    names=[]
    for key,(off,on) in EFFECTS.items():
        if key not in settings: continue
        name=on if settings[key]=='1' else off
        if name: names.append(name)
    # Enemy Control and the free camera use the same buttons: the free camera wins.
    if 'Enemy Control' in names and 'Restore Debug Camera' in names:
        names.remove('Enemy Control')
        print('Patches: Enemy Control skipped (it conflicts with the free camera)')
    # Rally that never decays means nothing without Rally.
    if 'No Rally Decay' in names and 'Disable Rally (HP Regain)' in names:
        names.remove('No Rally Decay')
    lod=MODEL_LOD.get(settings.get('model_lod','0'))
    if lod: names.append(lod)
    return names
SCENE_WIDTH=0x02196A6B-EBOOT_BASE
SCENE_HEIGHT=0x02196A7A-EBOOT_BASE
UI_WIDTH=0x02358554-EBOOT_BASE
UI_HEIGHT=0x0235855D-EBOOT_BASE


def read_settings(path):
    path = Path(path)
    # Path.read_text() defaults to the process locale; bbport.ini may contain
    # UTF-8 outside that encoding. Match the Windows launcher (encoding='utf-8').
    settings={}
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            key,sep,value=line.partition('=')
            if sep and not line.startswith('#'): settings[key.strip()]=value.strip()
    return settings


def render_size(settings,override=''):
    """Render resolution for the upscaler preset, or None for native."""
    if override:
        w,h=(int(v) for v in override.lower().split('x'))
        return (w,h)
    if settings.get('upscaler','fsr3')=='off': return None
    preset=int(settings.get('preset','0') or 0)
    scale=PRESET_SCALES[max(0,min(preset,len(PRESET_SCALES)-1))]
    if scale==1.0: return None
    # Even sizes (the game has half-resolution buffers).
    return tuple(max(2,round(v/scale/2)*2) for v in OUTPUT_SIZE)


def output_size(settings):
    """Output (UI) size from bbport.ini output_res, e.g. 3840x2160; 1920x1080 by default."""
    try:
        w,h=(int(v) for v in settings.get('output_res','').lower().split('x'))
        if w>0 and h>0: return (w,h)
    except ValueError:
        pass
    return OUTPUT_SIZE


def scaled_sizes(settings):
    """(render, output) for an output other than 1080p (above it, or 720p for the Steam Deck):
    the game renders at output / preset scale (or at the output size without upscaler) and the
    upscaler fills the output. None at 1080p and for TAA (native, live host targets only)."""
    out=output_size(settings)
    if out==OUTPUT_SIZE or settings.get('upscaler')=='taa': return None
    scale=1.0
    if settings.get('upscaler','fsr3')!='off':
        preset=int(settings.get('preset','0') or 0)
        scale=PRESET_SCALES[max(0,min(preset,len(PRESET_SCALES)-1))]
    render=tuple(max(2,round(v/scale/2)*2) for v in out)
    # A scene of exactly the UI coordinate space's size (1920x1080 at 4K Performance, the
    # ultrawide HUD canvas at 2560x1080 or 3840x1080 native) is indistinguishable from it: the
    # port's UI composition recognizes UI draws by that size (HUD gauges came out too long).
    # With Sharp UI the UI viewport (the output's size) and the 1920x1080 stage inside it count as
    # UI too: Native AA (scene at the output size) and 4K Performance (1920x1080) keep clear of them.
    for size in sorted({hud_canvas(out),ui_viewport(out,settings)}):
        if render==size: render=(size[0]-4,size[1]-2)
    return render,out


def resolution_writes(xml,size,app_version,segments,ui=OUTPUT_SIZE):
    writes=compile_patches(xml,[RESOLUTION_TEMPLATE],app_version,segments)
    replacements={SCENE_WIDTH:(0xB8,0x500,size[0]),
                  SCENE_HEIGHT:(0xB8,0x2D0,size[1]),
                  UI_WIDTH:(0xB8,0x500,ui[0]),
                  UI_HEIGHT:(0xB9,0x2D0,ui[1])}
    out=[]
    seen=set()
    for offset,data in writes:
        if offset in replacements:
            opcode,old,value=replacements[offset]
            if data!=bytes([opcode])+old.to_bytes(3,'little') or offset in seen:
                raise ValueError(f'unexpected resolution patch at {offset+EBOOT_BASE:#x}')
            data=bytes([opcode])+value.to_bytes(3,'little')
            seen.add(offset)
        out.append((offset,data))
    if seen!=replacements.keys():
        raise ValueError('resolution patch is missing scene/UI viewport instructions')
    return out


def hud_canvas(output):
    """The HUD's coordinate space for an output: 1920x1080 up to 16:9, wider (still 1080 high,
    even width) for ultrawide outputs, e.g. 2580x1080 for 3440x1440. The port scales it to the
    output uniformly (UiComposition, BB_UI_RES)."""
    w,h=output
    if w*OUTPUT_SIZE[1]<=h*OUTPUT_SIZE[0]: return OUTPUT_SIZE
    return (round(OUTPUT_SIZE[1]*w/h/2)*2,OUTPUT_SIZE[1])


def ui_viewport(output,settings=None):
    """The game's UI movie viewport for an output, in pixels: the HUD canvas (hud_canvas), or with
    Sharp UI (bbport.ini sharp_ui=1) the output's own size, so Scaleform draws its text, shapes and
    pictures for the output's pixels instead of for 1080 lines stretched afterwards (from Awaken's
    Lantern Engine, BB_SHARP_UI). The 1920x1080 stage is shown whole inside it, scaled up. Up to 16:9
    and taller screens: an ultrawide output keeps its widened 1080-high canvas. Even sizes, at most
    8192; never below 1920x1080. The port gets it as BB_UI_RES (run.py, UiComposition)."""
    canvas=hud_canvas(output)
    if (settings or {}).get('sharp_ui','0')!='1' or canvas!=OUTPUT_SIZE: return canvas
    k=min(output[0]/canvas[0],output[1]/canvas[1])
    if k<=1: return canvas
    return (min(8192,round(canvas[0]*k/2)*2),min(8192,round(canvas[1]*k/2)*2))


def ultrawide_writes(xml,output,app_version,segments):
    """ULTRAWIDE_TEMPLATE for `output`'s aspect ratio, without its scene and UI viewport sizes
    (resolution_writes). After resolution_writes: its 1920-wide HUD writes are replaced."""
    canvas=hud_canvas(output)[0]
    viewport={SCENE_WIDTH,SCENE_HEIGHT,UI_WIDTH,UI_HEIGHT}
    floats={CAMERA_ASPECT:(ULTRAWIDE_CANVAS/1080,output[0]/output[1]),
            HUD_PROJECTION_WIDTH:(ULTRAWIDE_CANVAS,canvas)}
    floats.update({site:(0.5*1920/ULTRAWIDE_CANVAS,0.5*1920/canvas) for site in MARKER_BIAS})
    old_width=ULTRAWIDE_CANVAS.to_bytes(3,'little')
    out=[]
    found=set()
    for offset,data in compile_patches(xml,[ULTRAWIDE_TEMPLATE],app_version,segments):
        if offset in viewport: continue
        if offset in floats:
            old,value=floats[offset]
            if len(data)!=4 or abs(struct.unpack('<f',data)[0]-old)>1e-3:
                raise ValueError(f'unexpected ultrawide value at {offset+EBOOT_BASE:#x}')
            data=struct.pack('<f',value)
            found.add(offset)
        elif len(data)==4 and data[0] in (0xB8,0xB9,0xBE) and data[1:]==old_width:
            # mov e?x, 2560 (the imm32's last byte is the next write's): the HUD canvas width.
            data=bytes([data[0]])+canvas.to_bytes(3,'little')
        out.append((offset,data))
    if found!=floats.keys():
        raise ValueError('ultrawide patch is missing camera/HUD values')
    return out


def eboot_segments(elf):
    phoff,=struct.unpack_from('<Q',elf,0x20)
    phentsize,phnum=struct.unpack_from('<HH',elf,0x36)
    segments=[]
    for i in range(phnum):
        kind,_,_,vaddr,_,_,memsz,_=struct.unpack_from('<IIQQQQQQ',elf,phoff+i*phentsize)
        if kind==1: segments.append((vaddr,vaddr+memsz))
    return segments


def eboot_bytes(elf,start,end):
    """The eboot's memory image at [start, end): its PT_LOAD file bytes, zero past their file size."""
    phoff,=struct.unpack_from('<Q',elf,0x20)
    phentsize,phnum=struct.unpack_from('<HH',elf,0x36)
    out=bytearray(end-start)
    for i in range(phnum):
        kind,_,offset,vaddr,_,filesz,_,_=struct.unpack_from('<IIQQQQQQ',elf,phoff+i*phentsize)
        low,high=max(start,vaddr),min(end,vaddr+filesz)
        if kind==1 and low<high: out[low-start:high-start]=elf[offset+low-vaddr:offset+high-vaddr]
    return bytes(out)


# The patches write bytes into the code of one build of the game. A game whose param.sfo says 01.09
# but whose eboot.bin holds other code (a base-game eboot beside an update's param.sfo, a modified
# eboot) got them written over other instructions and crashed at start (write fault at guest
# offset 0x20348b8). A fingerprint covers the game's original bytes everywhere a group of patches
# writes, so another region's build with the same code passes. Each group is checked on its own:
# an eboot.bin with only its frame-rate code changed (a 60 fps patch applied to the file, as some
# dumps ship it) still gets the resolution, ultrawide and effect patches, whose code is untouched.
# The groups' code does not overlap: Enemy Control rewrites code the FPS patches write too, so it
# is checked with them. Recompute the fingerprints with --print-fingerprint (after a run of
# CUSA03173 v01.09) when those patches change.
BUILTIN_XML=Path(__file__).resolve().parent.parent/'patches/Bloodborne.xml'
HEAP_PATCH='Increased Graphics Heap Sizes'
SHARES_FPS_CODE={'Enemy Control'}
PATCH_GROUPS={
    'fps':sorted({n for names in FPS_PRESETS.values() for n in names}|SHARES_FPS_CODE),
    'resolution':sorted({RESOLUTION_TEMPLATE,ULTRAWIDE_TEMPLATE,HEAP_PATCH}),
    'effects':sorted(({n for pair in EFFECTS.values() for n in pair if n}|set(MODEL_LOD.values()))-SHARES_FPS_CODE),
}
GROUP_OF={name:group for group,names in PATCH_GROUPS.items() for name in names}
GROUP_TEXT={'fps':'frame rate','resolution':'resolution (ultrawide)','effects':'effect options'}


def group_list(groups):
    """'frame rate, resolution (ultrawide) and effect options' for the groups given."""
    names=[GROUP_TEXT[g] for g in PATCH_GROUPS if g in groups]
    return names[0] if len(names)==1 else ', '.join(names[:-1])+' and '+names[-1]
FINGERPRINT_PATCHES=sorted({n for names in FPS_PRESETS.values() for n in names}|{RESOLUTION_TEMPLATE})
PATCH_FINGERPRINTS={'01.09':{
    'fps':'6a0f9b8e586dfb9e8cbfe15a852b72d07404589a4728497ebee5568f01bb1197',
    'resolution':'47357d5f72288b628769eb3f7b7a77b6cc60b29acfd215c9e259a6940c9d77f4',
    'effects':'49fbe0e9fddc3d02edc4b121f4f0b5a9a79705cb802460b7cf2d4d406771d70b',
}}


def patch_sites(xml,app_version,names=FINGERPRINT_PATCHES):
    """Sorted, merged [start, end) eboot ranges the named patches write."""
    ranges=[]
    for meta in ET.parse(xml).getroot().iter('Metadata'):
        if meta.get('Name') not in names or meta.get('AppVer')!=app_version: continue
        for line in meta.iter('Line'):
            offset=int(line.get('Address'),0)-EBOOT_BASE
            ranges.append((offset,offset+len(encode(line))))
    merged=[]
    for start,end in sorted(ranges):
        if merged and start<=merged[-1][1]: merged[-1]=(merged[-1][0],max(merged[-1][1],end))
        else: merged.append((start,end))
    return merged


def fingerprint(read,xml=BUILTIN_XML,app_version='01.09',names=FINGERPRINT_PATCHES):
    """SHA-256 over the named patches' sites as `read(start, end)` gives the eboot's bytes there."""
    digest=hashlib.sha256()
    for start,end in patch_sites(xml,app_version,names):
        digest.update(struct.pack('<QQ',start,end)+read(start,end))
    return digest.hexdigest()


def patch_fingerprint(elf,xml=BUILTIN_XML,app_version='01.09',names=FINGERPRINT_PATCHES):
    return fingerprint(lambda start,end: eboot_bytes(elf,start,end),xml,app_version,names)


def matching_groups_of(read,app_version='01.09'):
    """The PATCH_GROUPS whose original bytes the eboot has (all of them for a game version
    without fingerprints): only those may be patched."""
    expected=PATCH_FINGERPRINTS.get(app_version)
    if not expected: return set(PATCH_GROUPS)
    return {group for group,value in expected.items()
            if fingerprint(read,BUILTIN_XML,app_version,PATCH_GROUPS[group])==value}


def matching_groups(elf_path,app_version='01.09'):
    """matching_groups_of for eboot.elf (prepare.py)."""
    elf=Path(elf_path).read_bytes()
    return matching_groups_of(lambda start,end: eboot_bytes(elf,start,end),app_version)


def image_groups(image,app_version='01.09'):
    """matching_groups_of for eboot.bin's loaded image (its segments at their addresses), as
    run.py reads it before prepare.py has run."""
    return matching_groups_of(lambda start,end: bytes(image[start:end]).ljust(end-start,b'\0'),app_version)


def eboot_matches_patches(elf_path,app_version='01.09'):
    """False when eboot.elf (prepare.py) differs anywhere from the build the patches were made for."""
    return matching_groups(elf_path,app_version)==set(PATCH_GROUPS)


# The most one line can write: bb-probe takes no more, and no empty write either ("bad patch entry").
LINE_BYTES=4096


def short(text):
    return text if len(text)<=40 else text[:40]+'...'


def encode(line):
    """The bytes a patch line writes. ValueError, in words for the player, for a line that cannot be read."""
    kind,value=line.get('Type'),line.get('Value')
    if kind is None: raise ValueError('no Type')
    if kind not in ('bytes','bytes16','bytes32','bytes64','float32','float64','utf8','utf16'):
        raise ValueError(f'unsupported patch type {kind!r}')
    if value is None: raise ValueError('no Value')
    if not value.strip() and not kind.startswith('utf'): raise ValueError('an empty Value')
    try:
        if kind=='bytes': data=bytes.fromhex(value.replace(' ',''))
        elif kind=='float32': data=struct.pack('<f',float(value))
        elif kind=='float64': data=struct.pack('<d',float(value))
        elif kind=='utf8': data=value.encode()+b'\0'
        elif kind=='utf16': data=value.encode('utf-16-le')+b'\0\0'
        else: data=int(value,0).to_bytes(int(kind[5:])//8,'little')
    except OverflowError:  # below zero or too big
        raise ValueError(f'the Value {short(value)!r} does not fit in {kind}') from None
    except ValueError:
        what={'bytes':'pairs of hex digits','float32':'a number like 1.5','float64':'a number like 1.5'}
        raise ValueError(f'the Value {short(value)!r} is not {what.get(kind,"a number (hex needs 0x)")}') from None
    if len(data)>LINE_BYTES: raise ValueError(f'{len(data)} bytes, {LINE_BYTES} at most in one line')
    return data


def compile_patches(xml, names, app_version, segments):
    found={}
    for meta in ET.parse(xml).getroot().iter('Metadata'):
        if meta.get('Name') in names and meta.get('AppVer')==app_version and meta.get('AppElf','eboot.bin')=='eboot.bin':
            found[meta.get('Name')]=meta
    missing=[n for n in names if n not in found]
    if missing: raise ValueError(f'patches not found for app version {app_version}: {missing}')
    writes=[]
    for name in names:
        for line in found[name].iter('Line'):
            offset=int(line.get('Address'),0)-EBOOT_BASE
            data=encode(line)
            if not any(start<=offset and offset+len(data)<=end for start,end in segments):
                raise ValueError(f'{name}: address {line.get("Address")} is outside the eboot')
            writes.append((offset,data))
    return writes


# Third-party patch files (shadPS4/GoldHEN XML) in the data directory's patches/ folder.
# Every retail release with update 1.09 (the same executable): US, EU, UK, JP, Asia, then the
# editions with The Old Hunters.
BLOODBORNE_IDS={'CUSA00900','CUSA00207','CUSA00208','CUSA00299','CUSA01363',
                'CUSA03179','CUSA03173','CUSA03014','CUSA03023'}
# The Game of the Year editions (US, EU, JP, Asia) include The Old Hunters; the others need its
# add-on (the launcher's DLC folder).
OLD_HUNTERS_IDS={'CUSA03179','CUSA03173','CUSA03014','CUSA03023'}


# Patches only the port's own file has (patches/Bloodborne.xml of any version since 1.8).
PORT_ONLY_PATCHES={'Larger Frame Heaps'}


def port_patch_file(path, root):
    """A copy of the port's own Bloodborne.xml: one with patches only the port has, or one in another
    installation's patches folder (beside its run.py or bin/bb-probe.exe). Its isEnabled flags are the
    port's templates and defaults (the ultrawide template among them), not the player's choice: read
    as an external file, all of them were applied over the port's own patches (a 1440p output got
    the 21:9 template, the picture cut off)."""
    if any(meta.get('Name') in PORT_ONLY_PATCHES for meta in root.iter('Metadata')):
        return True
    port=Path(path).resolve().parent.parent
    return Path(path).name.lower()=='bloodborne.xml' and ((port/'run.py').is_file() or (port/'bin'/'bb-probe.exe').is_file())


def external_patches(directory, app_version='01.09', exclude=Path(__file__).resolve().parent.parent/'patches/Bloodborne.xml',
                     problems=None):
    """[(key, file, metadata)] of eboot patches for this version in directory/*.xml.
    key is "<file name>/<patch name>" (the launcher's selection, patches.json).
    problems: a list that gets (file name, why) of the files that cannot be read at all (the Mods page)."""
    found=[]
    directory=Path(directory)
    for path in sorted(directory.glob('*.xml')) if directory.is_dir() else []:
        if path.resolve()==Path(exclude).resolve(): continue  # the built-in file (patches/ in a checkout)
        # Left by another online app (a live map's play-log patch): not a patch for this port.
        if path.name.lower()=='bbbridge-live-map.xml': continue
        try:
            if path.is_dir(): raise ValueError('a folder; put the .xml file itself here')  # "Extract all" makes one
            root=ET.parse(path).getroot()
        except (ET.ParseError,LookupError,ValueError) as error:  # not XML, or in an encoding unknown here
            print(f'Patches: {path.name}: {error}',file=sys.stderr)
            if problems is not None: problems.append((path.name,str(error)))
            continue
        if port_patch_file(path,root):
            print(f"Patches: {path} is a copy of the port's own patch file (another installation's "
                  'patches folder?): not used as external patches')
            continue
        ids={e.text.strip() for e in root.iter('ID') if e.text}
        if ids and not ids&BLOODBORNE_IDS: continue
        for meta in root.iter('Metadata'):
            if meta.get('AppVer')==app_version and meta.get('AppElf','eboot.bin')=='eboot.bin':
                found.append((f'{path.name}/{meta.get("Name")}',path,meta))
    return found


def external_selection(found, config):
    """Selected external patches: patches.json {"enabled": [...], "disabled": [...]} overrides
    each file's isEnabled."""
    settings={}
    if config and Path(config).is_file():
        settings=json.loads(Path(config).read_text(encoding='utf-8'))
    enabled,disabled=set(settings.get('enabled',[])),set(settings.get('disabled',[]))
    return [(key,path,meta) for key,path,meta in found
            if key in enabled or (key not in disabled and meta.get('isEnabled','false').lower()=='true')]


def read_lines(meta):
    """[(offset, bytes, Address)] of a patch's lines. ValueError with the reason and the line for one that cannot be
    read: until 1.9.10 a missing Value or a number that does not fit its Type ended the whole start."""
    found=[]
    for number,line in enumerate(meta.iter('Line'),1):
        address=(line.get('Address') or '').strip()
        where=f'line {number} of the patch'+(f' ({short(address)})' if address else '')
        try:
            data=encode(line)
            if not address: raise ValueError('no Address')
            try:
                offset=int(address,0)-EBOOT_BASE
            except ValueError:
                raise ValueError('the Address is not a number (hex needs 0x)') from None
        except ValueError as error:
            raise ValueError(f'{where}: {error}') from None
        found.append((offset,data,address))
    return found


def unreadable(meta):
    """Why every start leaves this patch out, or None: for the Mods page, which has no eboot. Whether its addresses are
    inside the eboot is known at a start only (compile_external)."""
    try:
        read_lines(meta)
    except ValueError as error:
        return str(error)
    return None


def compile_external(selected, segments):
    """Writes of the selected external patches; a patch with a line that cannot be used is skipped whole."""
    writes=[]
    for key,_,meta in selected:
        try:
            ours=[]
            for offset,data,address in read_lines(meta):
                if not any(start<=offset and offset+len(data)<=end for start,end in segments):
                    raise ValueError(f'address {address} is outside the eboot')
                ours.append((offset,data))
        except ValueError as error:
            print(f'Patches: skipped {key}: {error}',file=sys.stderr)
            continue
        writes+=ours
        print(f'Patches: external {key} ({len(ours)} writes)')
    return writes


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--patches-dir',type=Path,help='third-party patch XML files (shadPS4 format)')
    p.add_argument('--patches-config',type=Path,help='patches.json: enabled/disabled external patches')
    p.add_argument('--xml',type=Path,default=Path(__file__).resolve().parent.parent/'patches/Bloodborne.xml')
    p.add_argument('--fps',choices=sorted(FPS_PRESETS),default='uncap')
    p.add_argument('--extra',default='',help='additional patch names, separated by ";"')
    p.add_argument('--app-version',default='01.09')
    p.add_argument('--out',type=Path,default=Path(__file__).resolve().parent.parent/'out')
    p.add_argument('--settings',type=Path,default=Path(__file__).resolve().parent.parent/'bbport.ini')
    p.add_argument('--game-dir',type=Path,default=Path(os.environ.get('BB_GAME_DIR','../CUSA03173')))
    p.add_argument('--render-res',default='',help='render resolution WxH (overrides the preset)')
    p.add_argument('--print-preset-size',action='store_true',help='print the selected preset size, if reduced')
    p.add_argument('--output-res',default='',help='output resolution WxH (the upscaler\'s; the UI stays 1920x1080)')
    p.add_argument('--print-scaled',action='store_true',
                   help='print "RENDER OUTPUT" (WxH) when bbport.ini selects an output other than 1080p')
    p.add_argument('--print-fingerprint',action='store_true',
                   help='print the patch groups\' fingerprints of <out>/eboot.elf (PATCH_FINGERPRINTS)')
    a=p.parse_args()
    if a.print_fingerprint:
        elf=(a.out/'eboot.elf').read_bytes()
        for group,names in PATCH_GROUPS.items():
            print(group,patch_fingerprint(elf,BUILTIN_XML,a.app_version,names))
        return
    if a.print_scaled:
        sizes=scaled_sizes(read_settings(a.settings))
        if sizes: print(f'{sizes[0][0]}x{sizes[0][1]} {sizes[1][0]}x{sizes[1][1]}')
        return
    if a.print_preset_size:
        settings=read_settings(a.settings)
        if 'BB_UPSCALER' in os.environ:
            settings['upscaler']='fsr3' if os.environ['BB_UPSCALER']=='fsr3' else 'off'
        if 'BB_UPSCALE_PRESET' in os.environ:
            settings['preset']=os.environ['BB_UPSCALE_PRESET']
        size=render_size(settings)
        if size: print(f'{size[0]}x{size[1]}')
        return
    # The patches are byte writes at the addresses of one game version: on another version they
    # would corrupt code. Such a game runs unpatched (run.sh/run.py then choose 30 FPS).
    version=game_app_version(a.game_dir)
    force=os.environ.get('BB_FORCE_PATCHES')
    if version and version!=a.app_version and not force:
        (a.out/'patches.bin').write_bytes(struct.pack('<8sQQ',b'BBPATCH2',EBOOT_BASE,0))
        print(f'Patches: game version {version}, patches are for {a.app_version}: none applied '
              '(30 FPS, no effect or resolution patches)')
        return
    groups=set(PATCH_GROUPS) if force else matching_groups(a.out/'eboot.elf',a.app_version)
    if not groups:
        (a.out/'patches.bin').write_bytes(struct.pack('<8sQQ',b'BBPATCH2',EBOOT_BASE,0))
        print(f'Patches: eboot.bin is not the {a.app_version} build the patches were made for: none '
              'applied (30 FPS, no effect or resolution patches; BB_FORCE_PATCHES=1 applies them)')
        return
    whole=groups==set(PATCH_GROUPS)
    if not whole:
        print(f'Patches: eboot.bin is not the clean {a.app_version} build: its '
              f'{group_list(set(PATCH_GROUPS)-groups)} code differs; only the {group_list(groups)} patches apply')
    fps_names=FPS_PRESETS[a.fps] if 'fps' in groups else []
    names=list(fps_names)
    if whole:  # the fixes' and other patches' code is not fingerprinted
        names+=FIXES+[n.strip() for n in a.extra.split(';') if n.strip()]
    names+=[n for n in effect_patches(read_settings(a.settings)) if n not in names and GROUP_OF.get(n) in groups]
    names,left_out=fair_play(names,online())
    if left_out:
        print(f'Patches: online play: {", ".join(left_out)} stay off (cheats and debug features are for offline '
              'play only, fair to the other players)')
    try:
        validate_patch_requirements(names,a.game_dir)
    except ValueError as error:
        # Missing debug fonts stopped the launch (and the in-game toggle's restart) outright:
        # the game starts without the debug menu instead.
        if DEBUG_MENU not in names: raise
        names.remove(DEBUG_MENU)
        print(f'Patches: {error}. The game starts without the debug menu')
    segments=eboot_segments((a.out/'eboot.elf').read_bytes())
    writes=compile_patches(a.xml,names,a.app_version,segments)
    fps_count=len(compile_patches(a.xml,fps_names,a.app_version,segments)) if fps_names else 0  # the first writes
    size=render_size(read_settings(a.settings),a.render_res) if a.render_res and 'resolution' in groups else None
    # The UI keeps the game's 1920x1080 coordinates even for a larger output: the port draws
    # it into the output-size image with a viewport scaled by output / 1920
    # (UiComposition::NativeViewport), so it is rasterized at the output resolution. Ultrawide
    # outputs widen those coordinates (hud_canvas; run.py passes the same size as BB_UI_RES).
    output=tuple(int(v) for v in a.output_res.lower().split('x')) if a.output_res else OUTPUT_SIZE
    ui=ui_viewport(output,read_settings(a.settings))
    if size:
        writes+=resolution_writes(a.xml,size,a.app_version,segments,ui)
        if hud_canvas(output)!=OUTPUT_SIZE:
            writes+=ultrawide_writes(a.xml,output,a.app_version,segments)
            names.append(f'ultrawide {output[0]}x{output[1]} (HUD {ui[0]}x{ui[1]})')
        elif ui!=OUTPUT_SIZE:
            names.append(f'Sharp UI {ui[0]}x{ui[1]}')
        if size[0]*size[1]>OUTPUT_SIZE[0]*OUTPUT_SIZE[1]:
            writes+=compile_patches(a.xml,[HEAP_PATCH],a.app_version,segments)
            names.append(HEAP_PATCH)
        print(f'Patches: scene {size[0]}x{size[1]}; UI {ui[0]}x{ui[1]}')
    if read_settings(a.settings).get('quit_to_desktop','1')!='0' and os.environ.get('BB_QUIT_TO_DESKTOP')!='0':
        # Quit to Desktop in the title and System menus (quit_menu.py; its texts are a mod layer).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import quit_menu
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            quit_menu.check_original(lambda start,end: eboot_bytes(elf,start,end))
            quit_menu.check_segments(eboot_segments(elf))
            writes+=quit_menu.code_writes()
            names.append('Quit to Desktop')
        except ValueError as error:
            print(f'Patches: {error}; Quit to Desktop skipped')
    if read_settings(a.settings).get('pc_menu','1')!='0' and os.environ.get('BB_PC_MENU')!='0':
        # PC Settings in the System menu (pc_menu.py; its texts are in Quit to Desktop's layer).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import pc_menu
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            pc_menu.check_original(lambda start,end: eboot_bytes(elf,start,end))
            writes+=pc_menu.code_writes()
            names.append('PC Settings')
        except ValueError as error:
            print(f'Patches: {error}; PC Settings skipped')
    if read_settings(a.settings).get('rebirth','1')!='0' and os.environ.get('BB_REBIRTH')!='0':
        # Rebirth at the Doll (rebirth.py; the talk script and texts are a mod layer).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import quit_menu, rebirth
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            rebirth.check_original(lambda start,end: eboot_bytes(elf,start,end))
            quit_menu.check_segments(eboot_segments(elf))
            writes+=rebirth.code_writes()
            names.append('Rebirth')
        except ValueError as error:
            print(f'Patches: {error}; Rebirth skipped')
    cloth_time_on=False
    if os.environ.get('BB_CLOTH_TIME')!='0':
        # A steady time step for the cloth (cloth_time.py: a stutter is no kick to capes and dresses).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import cloth_time
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            cloth_time.check_original(lambda start,end: eboot_bytes(elf,start,end))
            writes+=cloth_time.code_writes()
            names.append('Steady cloth time')
            cloth_time_on=True
        except ValueError as error:
            print(f'Patches: {error}; steady cloth time skipped')
    # Cloth as on PS4 steps with the steady time (cloth.py reads it): only with that one.
    if cloth_time_on and read_settings(a.settings).get('steady_cloth','1')!='0' and os.environ.get('BB_STEADY_CLOTH')!='0':
        # Cloth as at 30 FPS at any frame rate (cloth.py: time-corrected Verlet, damping and bend
        # stiffness per second as at 30 FPS, the PS4's).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import cloth
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            cloth.check_original(lambda start,end: eboot_bytes(elf,start,end))
            writes+=cloth.code_writes()
            names.append('Steady cloth')
        except ValueError as error:
            print(f'Patches: {error}; steady cloth skipped')
    if os.environ.get('BB_FOLIAGE_TIME')!='0':
        # Plants sway with the frame's time (foliage_time.py: the steady time of cloth_time.py, not a
        # step a frame: no faster sway at high frame rates, no jolts when frame times swing).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import foliage_time
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            foliage_time.check_original(lambda start,end: eboot_bytes(elf,start,end))
            writes+=foliage_time.code_writes()
            names.append('Plant sway time')
        except ValueError as error:
            print(f'Patches: {error}; plant sway time skipped')
    if os.environ.get('BB_AIR_DRAG')!='0':
        # Jumps as at 30 FPS at any frame rate (air_drag.py: the air drag per second of 30 FPS).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import air_drag
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            air_drag.check_original(lambda start,end: eboot_bytes(elf,start,end))
            writes+=air_drag.code_writes()
            names.append('Jumps as at 30 FPS')
        except ValueError as error:
            print(f'Patches: {error}; jumps as at 30 FPS skipped')
    if ('Uncap FPS++' in names or '90 FPS++' in names) and os.environ.get('BB_EFFECT_TIME')!='0':
        # Effects in whole 1/60 s steps (effect_time.py): updated more than 60 times a second, with
        # steps below 1/60, particles pile up (Ebrietas' fight down to 45 FPS uncapped, 30 at 90 FPS++).
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import effect_time
        elf=(a.out/'eboot.elf').read_bytes()
        try:
            effect_time.check_original(lambda start,end: eboot_bytes(elf,start,end))
            writes+=effect_time.code_writes(measured='Uncap FPS++' in names)
            names.append('Effects in 1/60 s steps')
        except ValueError as error:
            print(f'Patches: {error}; effect time skipped')
    if os.environ.get('BB_CRASH_GUARDS')!='0':
        # Crash guards (crash_guards.py): the game's own unchecked pointers that crashed players.
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import crash_guards
        elf=(a.out/'eboot.elf').read_bytes()
        pc_menu_end = max(
            (old_address + len(old_data) for old_address, old_data in writes if old_address == 0x50D9B00),
            default=None,
        )

        def check_guard_writes(label, candidate_writes):
            """Ensure candidate writes have no self-overlaps, patch collisions, or PC Settings table collisions."""
            for i, (address, data) in enumerate(candidate_writes):
                for old_address, old_data in writes:
                    if address < old_address + len(old_data) and old_address < address + len(data):
                        raise ValueError(f'{label} collision at {address:#x} with {old_address:#x}')
                if pc_menu_end is not None and address < pc_menu_end + 0x20 and pc_menu_end < address + len(data):
                    raise ValueError(
                        f'{label} collision at {address:#x} with PC Settings runtime table ({pc_menu_end:#x}..{pc_menu_end + 0x20:#x})'
                    )
                if address < 0x50D9C48 and 0x50D9C28 < address + len(data):
                    raise ValueError(f'{label} touches reserved PC Settings runtime range at {address:#x}')
                for other_address, other_data in candidate_writes[:i]:
                    if address < other_address + len(other_data) and other_address < address + len(data):
                        raise ValueError(f'{label} self-collision at {address:#x}')

        try:
            crash_guards.check_original(lambda start,end: eboot_bytes(elf,start,end))
            base_guards = crash_guards.code_writes()
            check_guard_writes('Crash guard', base_guards)
            writes += base_guards
            names.append('Crash guards')
        except ValueError as error:
            print(f'Patches: {error}; crash guards skipped')
        if 'Enable Screen Space Reflections (READ NOTE)' in names:
            # Structural SSR guard: if mipmap allocation returns NULL at 0x21C2461, restore r15 = [rbp-0x118]
            # and exit cleanly to 0x21C2937 before touching 0x21C24DC, 0x21C268B, or 0x21C2745.
            try:
                crash_guards.check_ssr_original(lambda start,end: eboot_bytes(elf,start,end))
                ssr_guards = crash_guards.ssr_code_writes()
                check_guard_writes('SSR guard', ssr_guards)
                writes+=ssr_guards
                names.extend(('SSR null guard', 'SSR loop-abort guard'))
            except ValueError as error:
                raise ValueError(f'SSR was requested but its null guard cannot be applied: {error}') from error
    if a.patches_dir and whole:
        # After the built-in ones: an external patch of the same bytes wins.
        selected=external_selection(external_patches(a.patches_dir,a.app_version,a.xml),a.patches_config)
        if selected and online():
            # Third-party patches can change anything, cheats included: offline only, like the port's own cheats.
            # The port's FPS presets and graphics settings cover online play.
            print(f'Patches: online play: the third-party patches {", ".join(item[0] for item in selected)} stay off '
                  '(offline only)')
            selected=[]
        fps_ranges=[(offset,offset+len(data)) for offset,data in writes[:fps_count]]
        # The resolution code (the template's sites, whatever size): the port sets it from the output
        # resolution and lays out its UI and upscaler for that size. An external resolution patch
        # over it mixed two sizes (a 21:9 2560x1080 patch on a 1440p output: the picture cut off).
        res_ranges=[(offset,offset+len(data)) for offset,data in
                    resolution_writes(a.xml,OUTPUT_SIZE,a.app_version,segments)] if 'resolution' in groups else []
        external=[]
        for item in selected:
            ours=compile_external([item],segments)
            if res_ranges and any(start<offset+len(data) and offset<end
                                  for offset,data in ours for start,end in res_ranges):
                print(f'Patches: external {item[0]} skipped: the port sets the resolution itself '
                      "(the launcher's Output resolution, ultrawide sizes included)")
                continue
            # An FPS patch of its own (e.g. "60FPS (no deltatime)", at 60 FPS++'s addresses with
            # other values) replaces the built-in preset whole: applied over it, the two mixed.
            if fps_count and any(start<offset+len(data) and offset<end
                                 for offset,data in ours for start,end in fps_ranges):
                print(f'Patches: external {item[0]} replaces the built-in {", ".join(fps_names)}')
                writes=writes[fps_count:]
                names=[n for n in names if n not in fps_names]
                fps_count=0
            external+=ours
        writes+=external
    # BBPATCH2: the patch base, so the loader can rebase pointers the patches write into
    # relocated slots (60/90 FPS++ replace function pointers).
    blob=struct.pack('<8sQQ',b'BBPATCH2',EBOOT_BASE,len(writes))
    for offset,data in writes: blob+=struct.pack('<QQ',offset,len(data))+data
    (a.out/'patches.bin').write_bytes(blob)
    print(f'Patches: FPS preset {a.fps}; {len(writes)} writes from {names or "none"}')


if __name__=='__main__':
    main()
