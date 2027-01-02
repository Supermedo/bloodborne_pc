# SPDX-License-Identifier: GPL-2.0-or-later
"""What's new: shown over the launcher at its first start in a new version (VERSION_TEXT, so every beta
counts), and again from Help > What's new (and the Play page's "New in version" line until seen).
NOTES holds each version's notice (what players must know or do, in every language: bbport_lang_news) and its changes (in English, like the
release notes on GitHub). A version without notes shows nothing at start."""
import bbport_theme as theme
import bbport_two_play as two_play

L = None  # bbport_launcher_win, set by bind()


def bind(module):
    global L
    L = module


def _(*texts):
    return L._(*texts)


def notes(version):
    """(notice, [(section, [change, ...]), ...]) of a version, or None."""
    return NOTES.get(version)


NOTES = {
    '1.9.8.5': (
        None,
        [('Graphics', [
            'Fixed: a broken or smeared picture for the whole session after a load (the game rewrote a command '
            'buffer it had already submitted), and a smeared, frozen-looking picture from the first camera turn on '
            '(a saved pipeline was lost after a start with an empty shader cache).',
            'Fixed: rainbow tiles on hit enemies, a light line along the top in cutscenes.',
            "Shaders follow the PS4 GPU's rules for NaN and infinity, and a NaN or infinity written to a float "
            "render target becomes 0 or its largest number (black blotches after Vicar Amelia's cutscene with "
            'screen-space reflections).',
            'Vertex inputs without data, draws without a pixel shader and the reuse of vertex shaders are fixed (an '
            'NVIDIA device loss, broken geometry).',
            'Crash fixes: the copy shader, switching frame generation off, a damaged command buffer, nothing sent '
            'to the GPU while the swapchain is made again, and a damaged shader cache record no longer stops the game.',
            'FSR 4.1.2 uses AMD SDK 2.4 (Vulkan and DX12), FSR 4.1 sharpening works with SDR output, Radeon RX 6000 '
            'cards get object motion vectors, and DLSS Frame Generation gets its jitter and motion vectors in the '
            "units NVIDIA's SDK asks for.",
            'The shader cache is built again at the first start: the first load takes longer.',
        ]),
         ('Performance', [
            'Shaders are built in the background: a new effect no longer stops the game while it compiles ("New '
            'shaders while playing": "Wait for each" is the old way).',
            'Fewer frame drops when the game writes to memory the GPU uses, and with 6 or more CPU threads the GPU '
            'thread runs small copies itself instead of waiting for them.',
            'Frame rate: more of what the game ties to a 30 FPS frame follows the frame rate, and a frame cap holds '
            'its number (120 held about 118.5).',
         ]),
         ('Game', [
            'Game of the Year dumps with the 1.09 code get the 1.09 patches again.',
            'Patches for the Laurence cutscene hang, a crash when talking to NPCs and the render command limit.',
            'US and other retail editions start on older CPUs, and the launcher accepts them.',
            'Offline Chalice Glyphs: glyph dungeons without a server.',
         ]),
         ('Launcher', [
            'Borderless fullscreen option.',
            '"Check the game files" no longer calls a clean game damaged.',
            'Model detail "Highest" is never set automatically; every new installation gets its automatic settings.',
            'Save backups are also kept outside the port folder, and the launcher opens where it was closed.',
            'Signing in keeps asking after "already signed in" instead of staying offline.',
            'Discord Rich Presence shows hunter stats. Korean: text input, PC Settings and launcher texts.',
            'Closing the window ends the game at once; fault reports name the thread, and a hang writes thread '
            'snapshots to the log.',
         ]),
         ('Seamless co-op', [
            'Its own desktop shortcut and Steam entry ("Bloodborne Seamless co-op", on the Seamless co-op page): '
            'both start Seamless co-op straight away. The normal game keeps its own.',
            'A teammate whose character comes back hidden after a re-join is shown again, and a third player can '
            'join a room that already has a guest.',
            'The Seamless co-op engine has every fix above.',
         ])]),
    '1.9.8.5 beta 3': (
        None,
        [('Graphics', [
            'Fixed: a broken or smeared picture for the whole session after a load. The game rewrote a command '
            'buffer it had already submitted before the GPU thread read it; every submitted buffer is now copied '
            'first (BB_COPY_GPU_BUFFERS=0: as before).',
            'Fixed: a smeared, frozen-looking picture from the first camera turn on (the motion blur kept blurring '
            'the last frame). After a start with an empty shader cache, one saved pipeline could be lost for the '
            'whole next session.',
            'The shader cache is built again at the first start: the first load takes longer.',
        ]),
         ('Performance', [
            'Shaders are built in the background by default: a new effect no longer stops the game while it '
            'compiles; for a moment it is not drawn instead ("New shaders while playing": "Wait for each", or '
            'BB_ASYNC_PIPELINES=0: as before).',
            'Fewer frame drops when the game writes to memory the GPU uses: one fault opens a larger window, and '
            'a fault where no texture lives skips the texture lock (BB_FAULT_MERGE=0, BB_FAULT_TEX_SKIP=0: as before).',
            'With 6 or more CPU threads the GPU thread runs small copies itself instead of waiting for them '
            '(BB_COPY_HELP=0: as before).',
         ]),
         ('Seamless co-op', [
            'Its own desktop shortcut and Steam entry ("Bloodborne Seamless co-op", on the Seamless co-op page): '
            'both start Seamless co-op straight away with the saved settings. The normal game keeps its own.',
            'The Seamless co-op engine has all of the above.',
         ])]),
    '1.9.8.5 beta 2': (
        None,
        [('Graphics', [
            "To test: black blotches on characters and floors after Vicar Amelia's cutscene with screen-space "
            "reflections on. Shaders follow the PS4 GPU's rules where Vulkan leaves NaN and infinity open "
            "(min/max, clamping, legacy multiplies, compares; BB_GCN_FLOAT=0: as before), and a NaN or "
            "infinity written to a float render target becomes 0 or its largest number (BB_NAN_GUARD=0: as before).",
            "To test: DLSS Frame Generation gets its jitter and motion vectors in the units NVIDIA's SDK asks for.",
            'A vertex input without data was an undefined format (an NVIDIA device loss followed); a draw '
            'without a pixel shader takes its clip-plane discard from its own vertex shader, also from a '
            'preloaded cache; a vertex shader is reused only with the same binding base.',
            'Nothing is sent to the GPU while the swapchain is made again (resizing, HDR, frame generation).',
            'Closing the window ends the game at once (a driver could keep it running in the background).',
            'The shader cache is built again at the first start: the first load takes longer.',
        ]),
         ('Performance', [
            'A sampler taken out of the cache is destroyed once the GPU is done with it, not at once.',
         ])]),
    '1.9.8.5 beta 1': (
        None,
        [('Game', [
            'Game of the Year dumps with the 1.09 code get the 1.09 patches again (they started without them).',
            'Patches for the Laurence cutscene hang, a crash when talking to NPCs and the render command limit.',
            'US and other retail editions start on older CPUs, and the launcher accepts them.',
            'Frame rate: more of what the game ties to a 30 FPS frame follows the frame rate, and a frame cap '
            'holds its number (120 held about 118.5).',
            'Offline Chalice Glyphs: glyph dungeons without a server.',
        ]),
         ('Graphics', [
            'Fixed: rainbow tiles on hit enemies, a light line along the top in cutscenes.',
            'Three crash fixes (copy shader, switching frame generation off, a damaged command buffer), and '
            'fixes from other ports: stale descriptor tables and vertex inputs, constant engine waits, shared '
            'memory barriers in compute shaders, every mip level in depth copies, draws without an index '
            'buffer, and a damaged shader cache record no longer stops the game.',
            'FSR 4.1.2 uses AMD SDK 2.4 (Vulkan and DX12), Radeon RX 6000 object motion fixes, FSR 4.1 '
            'sharpening with SDR output.',
            'The shader cache is built again at the first start: the first load takes longer.',
         ]),
         ('Launcher', [
            'Borderless fullscreen option.',
            '"Check the game files" no longer calls a clean game damaged.',
            'Model detail "Highest" is never set automatically; every new installation gets its automatic settings.',
            'Save backups are also kept outside the port folder.',
            'The launcher opens where it was closed.',
            'Signing in keeps asking after "already signed in" instead of staying offline.',
            'Discord Rich Presence shows hunter stats.',
            'Korean: text input, PC Settings and launcher texts.',
            'Fault reports name the thread and driver frames, and a hang writes thread snapshots to the log.',
         ]),
         ('Seamless co-op', [
            'To test: a third player joining a room that already has a guest (the lookup of that guest had no online '
            'version).',
            'To test: a teammate whose character comes back hidden after a re-join is shown again (the log says '
            'when it happens).',
         ])]),
    '1.9.8.4': (
        None,
        [('Seamless co-op', [
            'The Russia route works for Seamless co-op too: with it on (Online page or the Seamless co-op page), '
            'Seamless co-op connects through the relay in Kazakhstan to the seamless server. It went straight to '
            'the server before, which networks in Russia block.',
            'Chalice glyph search finds every SuperMedo dungeon in Seamless co-op (a server fix, live already).',
        ])]),
    '1.9.8.3': (
        None,
        [('Online', [
            "Russia route (Online page, SuperMedo Server): for players whose network in Russia cannot reach the "
            'SuperMedo server. The game and the launcher connect through a relay in Kazakhstan to the same server '
            'and the same players. Leave it off if online already works for you.',
        ]),
         ('Seamless co-op', [
             "Your own world's progress stays yours: after helping in another hunter's world, your world came back "
             "with their world's state (bosses, doors, Chalice items they did not have). The host's world written "
             "into the guest is no longer kept as the guest's own progress.",
             "The Bath Messengers in the Hunter's Dream talk again in seamless co-op: they waited for the 'hat' "
             'event to end, which stayed on as a world flag shared by the team.',
         ])]),
    '1.9.8.2': (
        None,
        [('Online', [
            'Summoning the same hunter again (on the next layer of a Chalice dungeon, or after a summon ended) '
            'joins again: when the old connection to them had died, the summon never reached them and the host '
            "waited a minute for nobody. A connection that stopped answering is now made anew, through the "
            "server's relay when routers block the direct way.",
        ])]),
    '1.9.8.1': (
        None,
        [('Seamless co-op', [
            'Seamless co-op starts again with mods whose event files hold an empty event: it stopped with '
            '"Making the co-op event files failed".',
        ])]),
    '1.9.8': (
        None,
        [('Seamless co-op (new)', [
            "Seamless co-op is here: BBSC 1.0.0 (Yharnam Together) on its own Seamless co-op page under Online "
            "play, on SuperMedo's seamless server with your SuperMedo account. Up to 5 hunters stay together "
            'through deaths, lamps and areas.',
            "It runs on this port's own engine with every setting of this launcher: picture, frame rate, controls, "
            'mods and patches. The normal game and normal online play are unchanged.',
            "BBSC's co-op screens are in the game: the team screen at the title (F2 in the game), the party HUD, "
            'the compass, team pings (T), the map (M), trades, duels and travelling together. On a controller, '
            'hold View/Back (the touchpad on PlayStation) for the map and tap it twice for a ping.',
            "Each teammate's character picture shows in the party list, on the compass and on the map.",
            "The team plays the host's world and its progress stays in the host's save. A player who joins is "
            'placed next to the host; a new character joining late gets the starter weapons.',
            'Host rules: enemy difficulty with a Custom choice (your own health, damage and poise, 1 to 10), a '
            'Revival switch, boss tempo, Rot and travelling together.',
            'Seamless co-op keeps its own save folder (seamless\\user); a new game is recommended.',
        ]), ('Parties and online', [
            'Parties: make a party code on the Online page and send it to your friends. In a party, your summon '
            "signs and Beckoning Bell find only your party's hunters, with no level limit.",
            'Sign in to SuperMedo Server with your Online ID and password, or make a new account, not only with '
            'Discord.',
            'Cheat and debug patches are left out of online games; with one on, Play asks what to do.',
            'Back online by itself after a dropped connection; a player who joins again is no longer kicked; '
            "players who needed a VPN join through the server's relay; no more short freeze about once a minute.",
        ]), ('Performance and fixes', [
            'Faster locks inside the engine: a few more frames per second. Three rare freezes fixed.',
            'Low latency is Auto by default: NVIDIA Reflex and Boost on NVIDIA cards, off on the others.',
        ]), ('Trophies, saves and patches', [
            'A pop-up shows each trophy as you earn it, with its own picture and a short chime.',
            'Characters deleted in the game no longer show in the launcher; named backups are kept.',
            'Every patch in the list is from the public community list or written for this port.',
        ])]),
    '1.9.8 beta 14': (
        None,
        [('Online', [
            "Seamless co-op: the Doll's level-up message shows only once, as in the normal game, and her talk "
            'no longer gets stuck after a level up (she sat down and nothing happened until you travelled).',
            'Seamless co-op start message: Seamless co-op keeps its own save folder; a new game is recommended, and '
            'main-game saves can be put into the seamless folder by hand at your own risk.',
            'Seamless co-op no longer closes with a "GPU library assertion failed" error (code 23) when the game '
            'hands the graphics an unreadable shader: that one draw is skipped instead.',
            "Seamless co-op keeps its own co-op event files over a mod's (MOAL's turned floors red and broke co-op "
            "events): such a mod's event files are not used in seamless, its other files are.",
        ])]),
    '1.9.8 beta 13': (
        None,
        [('Online', [
            'Seamless co-op host rules: Enemies has a Custom choice with your own health, damage and poise '
            "multipliers (1 to 10), and a Revival switch: off, a fallen hunter dies for real instead of going down.",
            "The Doll's level-up message no longer comes back at every talk in Seamless co-op, and leaving her talk "
            'quickly no longer leaves it stuck.',
        ])]),
    '1.9.8 beta 12': (
        None,
        [('Online', [
            "Seamless co-op plays the host's world: every time the team starts, its world is made from the host's "
            "own save, and the progress stays in the host's save. Guests get their own world back when they play "
            'alone.',
            'A player who joins the team is placed next to the host, a new character too.',
            'Going back to the title and loading another save no longer stops players joining each other until '
            'the game is restarted.',
            'A new character who joins a team late gets the starter weapons (Saw Cleaver, Hunter Axe, Threaded '
            'Cane, Hunter Pistol and Hunter Blunderbuss).',
            'Seamless co-op plays at your own frame rate setting, as the normal game does.',
            'Starting Seamless co-op reminds you to use a new character, not your main save.',
        ])]),
    '1.9.8 beta 11': (
        None,
        [('Online', [
            "Seamless co-op shows each teammate's character picture in the party list, on the compass and on the "
            'map. Your picture is taken from your hunter as they look now, and taken again when you change outfit.',
        ]), ('Patches', [
            'Every patch in the patch list is now from the public community list or written for this port.',
        ])]),
    '1.9.8 beta 10': (
        None,
        [('Online', [
            'Seamless co-op on a controller: hold View/Back (the touchpad on a PlayStation pad) for the map, tap it '
            'twice for a ping. The map and the co-op team are also in the game menu, under System.',
            "Seamless co-op runs as a release build, as BBSC's own releases do.",
        ])]),
    '1.9.8 beta 9': (
        None,
        [('Online', [
            "Seamless co-op runs on this port's own engine now (bin\\bb-probe-seamless.exe, built with BBSC "
            "1.0.0's co-op), started by this launcher with every one of its settings: picture, controls, mods and "
            'patches. The normal game and its engine are unchanged.',
            "BBSC's co-op screens are in the game: the team screen at the title (your team, invites, quick match, "
            'the world, Begin the hunt or Alone; F2 opens it in the game), the party HUD, the compass, team pings '
            '(T), the map (M), trades, duels and travelling together.',
        ])]),
    '1.9.8 beta 8': (
        None,
        [('Online', [
            "Seamless co-op is BBSC 1.0.0 (BBSC: Yharnam Together) now, on its own Seamless co-op page under Online "
            "play: it plays on SuperMedo's seamless server with your SuperMedo account, and your party is your co-op "
            'team. The host rules (enemies, boss tempo, Rot, travelling together) are on that page; the picture '
            'follows yours. The normal online game is as before.',
            "BBSC 1.0.0 keeps its characters in its own folder (seamless\\user): the earlier Seamless co-op's "
            'characters are not moved there. Everyone in a seamless session needs this version.',
        ])]),
    '1.9.8 beta 7': (
        None,
        [('Trophies', [
            'A pop-up shows each trophy as you earn it, with its own picture from your game and a short chime '
            '(BB_TROPHY_SOUND=0 turns the chime off, BB_TROPHY_POPUPS=0 the pop-up).',
        ]), ('Performance', [
            'Faster locks inside the engine: a few more frames per second, and a rare freeze between two locks is '
            'gone.',
            'Low latency is Auto by default: NVIDIA Reflex and Boost on NVIDIA cards, off on the others. Its '
            'settings are translated now.',
        ]), ('Game and saves', [
            'Characters deleted in the game no longer show in the launcher.',
            "The game files check's list of the 1.09 files is fixed.",
            'Windows: every open game file keeps its own read position.',
            'For crash reports: BB_GPU_CHECKPOINTS=1 records where the GPU was when it stopped (code 23 crashes). '
            'Off by default.',
        ])]),
    '1.9.8 beta 6': (
        None,
        [('Online', [
            'Sign in to SuperMedo Server with your Online ID and password, or make a new account, not only with '
            'Discord: on the Online page, at Play, and in the setup guide.',
            'Cheat and debug patches are left out of online games (Seamless co-op too). With one on, Play asks: online '
            'without it, or this one start offline with it.',
            'Seamless co-op: new difficulty steps (Normal is gentler now), the party box shows there too, and the '
            'Online page says who hosts and when new characters get the bells.',
            'Parties take 5 hunters now, for Seamless co-op with 4 guests.',
            'Seamless co-op: dead and watching a hunter, your unseen body now goes with them, so their area stays '
            'loaded and you see them, also far from where you fell.',
            "Seamless co-op: a guest who dies while the host fights a boss now watches the fight instead of waking "
            'at the lamp (when the boss bar had not come up on their own screen).',
            'Co-op: a player whose game dropped and who joins again is no longer kicked by the host right away '
            '(the host kept the old, dead connection to them). They show up again.',
            'Online: connections to the servers are kept and reused, so each call waits one trip instead of two '
            'or more. Far from the servers this ends the short freeze about once a minute.',
            "Co-op: players behind their provider's shared address (they needed a VPN) join through the server's "
            'relay when only one way gets through, instead of failing.',
            "A character played in Seamless co-op gets the game's own bells back when it is played normally (they "
            "showed as ?GoodsName? and did nothing), and BBSC's items have names in every language.",
        ]), ('Saves', [
            "Seamless co-op's characters and BBSC's own backups are never offered to your normal saves.",
            'Automatic backups you named are kept, and a backup added from a file no longer stops the next one.',
        ])]),
    '1.9.8 beta 5': (
        None,
        [('Online', [
            "Seamless co-op: BBSC's own direct channel between players works now. The port refused it, so warps, "
            "world sync and the host's progress went the long way through the server's relay, late.",
            'Seamless co-op settings on the Online page: the difficulty (how much stronger enemies and bosses get '
            "for every guest) and BBSC's main options. The host's settings count for the whole session.",
            "Seamless co-op's bells are given once you reach the Hunter's Dream, not at the very start.",
            "Looking up another player by name no longer fails on SuperMedo's servers.",
        ])]),
    '1.9.8 beta 4': (
        None,
        [('Online', [
            'Seamless co-op has its own characters again. Beta 3 played your normal ones, and Seamless co-op '
            'swaps their bells for its own items: back in the normal game they showed as "?GoodsName?" and the '
            'bells were gone. If that happened to you, put back a backup from before you played Seamless co-op '
            '(Saves page).',
            'The Saves page follows your choice: with Seamless co-op chosen it shows, backs up and restores '
            "Seamless co-op's characters, and offers your normal characters to copy in.",
            "Parties: a box beside the party code shows who is in your party, with each hunter's level and who "
            'is online. It updates by itself.',
            'Test connection no longer says the Seamless co-op game server is not reachable.',
        ])]),
    '1.9.8 beta 2': (
        None,
        [('Online', [
            "SuperMedo Seamless co-op (beta): BBSC's seamless co-op on SuperMedo's own seamless server, with your "
            'SuperMedo account. Choose it on the Online page; everyone in a session picks it.',
            'Parties: make a party code on the Online page and send it to your friends. While you are in a party, '
            "your summon signs and your Beckoning Bell find only your party's hunters, with no level limit.",
            'Back online by itself after a dropped connection, within a minute.',
        ]), ('Fixes', [
            'Two rare freezes fixed (the game could hang for good while loading areas or adding new shaders).',
        ])]),
    '1.9.7': (
        None,
        [('Fixes', [
            'Updates install safely: the new version is put in place in one step and undone when Windows holds a '
            'file, so an update can no longer leave a launcher that does not start ("Failed to start embedded '
            'python interpreter").',
            'Restart Game in PC Settings keeps you online: the game came back signed out before.',
            'Graphics for your PC: no sharpening on top of FSR 4 (it left flaws along edges), and a new graphics '
            'card gets its own upscaler (DLSS on a GeForce RTX). The frame rate you chose stays.',
            'Saves and settings are written in one piece, so a crash or a full disk cannot cut them in half.',
            'Starting from the desktop shortcut or Steam without an online account plays offline instead of '
            'failing.',
        ]), ('Checks before you play', [
            'The launcher tells you when Windows sees a graphics card that Vulkan does not, when the game folder '
            'is in OneDrive, when a driver is too old, when a runtime for AMD\'s FSR 4 is missing, and when the '
            'firewall blocks the game.',
            'A changed eboot.bin is swapped for a clean copy found on your PC, and Help can check every game file.',
        ]), ('Launcher', [
            'Achievements can be brought over from another installation.',
            'Help asks on our forum now: Help & Support on forum.bbport.de. The Discord invite works again.',
            'Search finds more of what players ask for, and the side bar fits small windows.',
        ])]),
    '1.9.6': (
        None,
        [('Fixes', [
            'Online: "Failed to connect to Bloodborne server" at Play Online on some PCs is fixed. The port now '
            "carries Let's Encrypt's root certificates itself, so it trusts SuperMedo Server even before Windows "
            "has downloaded them, and Windows' own check gets the server's whole certificate chain.",
        ])]),
    '1.9.5': (
        None,
        [('Online', [
            'SuperMedo Server, our own online servers, is the default: sign in with Discord or make a free '
            'account on the Online page.',
            'Co-op through a relay when routers block a direct connection, and over the LAN for players behind '
            'the same connection.',
        ]), ('Gameplay at any frame rate', [
            'Capes and cloth hang as on the PS4 and no longer spaz out when the frame rate stutters.',
            "Plants sway with the time that passed: no more jolting or rushing grass (Hemwick's lavender).",
            'Jumps go as far at any frame rate as on the PS4.',
            "Ebrietas: no more particle pile-up above 60 FPS, and her arena no longer loses its map and "
            'textures.',
        ]), ('Crashes and fixes', [
            'The most common random crash (ucrtbase.dll, often after about an hour) is fixed.',
            'Error 21 at start (memory in use by another program) no longer stops the game.',
            'Rebirth at the Doll: no T-pose, free levels again, and leaving the level-up screen undoes it.',
            'Common mistakes repaired for you: read-only saves, saves in the wrong folder, antivirus locks, '
            'game files from a PKG tool.',
        ]), ('New', [
            "PC Settings in the game's own System menu, for the controller.",
            'Low latency (Reflex, Anti-Lag 2), VRR, and new shaders built in the background: All graphics > '
            'Frame rate.',
            'FPS counter: choose its lines and colours (All graphics > FPS counter).',
            'Discord status with your area, boss and level; Discord and website buttons in the side bar.',
            'FSR 4.1.2 and ML frame generation 4.0.2 on AMD (experimental).',
            "This window: Help > What's new opens it again.",
        ])]),
    '1.9.5 beta 10': (
        None,
        [('Fixes', [
            'Ebrietas: the big frame drops in her fight are gone. Above 60 FPS (Uncap FPS++ and 90 FPS++), '
            'effects now step in whole 1/60 s, so her particles no longer pile up.',
            'Ebrietas: her arena no longer loses its map and textures until a restart, when the game leaves '
            'a table empty for a moment.',
            'Launcher: opening it from the tray no longer closes it.',
            'Object motion vectors: shown as unavailable, with the reason, on RX 6000 and older Radeons and on '
            'cards under 6 GB, where the game runs without them anyway.',
        ]), ('New options (All graphics > Frame rate, all off by default)', [
            'Low latency: NVIDIA Reflex on GeForce, AMD Anti-Lag 2 on Radeon.',
            'Variable refresh rate for G-Sync and FreeSync displays.',
            'Send frames to the GPU in parts: about 2 ms less lag (not on AMD Radeon, where it is slower).',
            'New shaders while playing: built in the background, without stutter.',
        ]), ('Also', [
            'Faster starts: saved shaders are built on all CPU cores, and the driver keeps its own compiled '
            'shaders between starts.',
            'Fresher input: the controller is read as the game asks for it, keyboard and mouse every '
            'millisecond.',
            'FPS counter: choose its lines (FPS, frame time, render latency, VRAM, GPU, CPU, RAM, graph) in All '
            'graphics > FPS counter or the in-game menu. Render latency has its own line, off by default. '
            'Value colours: colour-coded (green, orange, red) or plain grey.',
            "This window: what has changed, at the first start of each new version; Help > What's new opens "
            'it again.',
            'Our Discord and website: two buttons at the bottom of the side bar. Come say hi!',
            'The low latency options in every launcher language.',
        ])]),
}
# 1.9.8.6 is 1.9.8.5 with a new Seamless co-op engine (button icons, party HUD): the same notes.
NOTES['1.9.8.6'] = NOTES['1.9.8.5']
NOTES['1.9.8.7'] = (
    None,
    [('Fixes', [
        'Fixed: the game closing with a lost GPU ("device lost") after 15 to 75 minutes on some PCs. A particle '
        'effect sometimes asked the GPU for billions of work groups, and the GPU hung until Windows reset it. '
        'Such a request is now skipped, and the log names the shader.',
        "Fixed: a crash when the driver's shader cache was saved while the PC was short on memory. It is saved "
        'later instead.',
        'The launcher no longer calls a lost GPU "video memory full" when the log also shows texture memory '
        'pressure.',
     ]),
     ('Performance', [
        'Screen-space reflections cost less at 1440p and 4K: native 4K went from about 62 to 83 FPS on an '
        'RTX 5080.',
     ]),
     ('Seamless co-op', [
        'The Seamless co-op engine is the one from 1.9.8.6.',
     ])])
NOTES['1.9.8.8'] = (
    None,
    [('Smoother frame times', [
        'Frames are shown at an even rhythm. With low latency on (the default on NVIDIA) the spread between '
        'frames went from about 0.5 ms to about 0.1 ms on the test PC, and in the 60 FPS mode from 0.55 ms to '
        '0.1 ms or less.',
        'The 30, 60 and 90 FPS modes no longer keep two frames waiting: with low latency on, input lag went from '
        'about 50 ms to about 6 ms.',
        'The present thread runs at a higher priority and waits wake up on time more often.',
     ]),
     ('Linux', [
        "FSR 4.1.2 can be chosen on Linux: it plays a set you record from AMD's SDK 2.4 DLL with tools/fsr4cap "
        '(FSR_VERSION=4.1.2, folder fsr4_412).',
        'Recording on RDNA 4 cards (RX 9070) now gives the right shaders, for 4.1.1 too. Thanks to the tester who '
        'found it.',
     ]),
     ('Seamless co-op', [
        'The Seamless co-op engine is the one from 1.9.8.6.',
     ])])
NOTES['1.9.8.9'] = (
    None,
    [('Fewer hitches', [
        'Far less shader stutter after loading in: the shaders for motion vectors are now saved and loaded at '
        'the start like the others. On the test PC: none built on the test route, and about 25 instead of '
        '120 to 280 in a real session. The first start after the update builds the shaders once more.',
        'Reflex no longer oversleeps: the sleep ends as soon as the GPU has finished the frame, and never lasts '
        'more than about two frames. Sleeps of 10 to 37 ms after a hitch are gone.',
        'Fewer short hitches when the game reads back from the GPU: on NVIDIA the data is copied on a second '
        'queue instead of waiting for the whole GPU. About 3 times fewer of these hitches on the test PC.',
        'Smaller load-in hitches on cards with 8 GB or more: upload memory is made at the start and kept, new '
        'textures are uploaded ahead of the frame, and the upscaler (DLSS, FSR) is prepared on a menu frame. '
        'The first frame in the world went from about 170 to about 50 ms on the test PC.',
     ]),
     ('Low-end PCs', [
        'Cards with less than 7 GB and integrated GPUs keep the memory use they had: none of the reserves above.',
     ]),
     ('Seamless co-op', [
        'The Seamless co-op engine is the one from 1.9.8.6.',
     ])])
NOTES['1.9.9'] = (
    None,
    [('Online', [
        'Online play works with the Traditional Chinese text and with the CUSA03023 game: the game asked for an '
        'empty server address and stopped at "cannot obtain server information". Thanks to Moodow for the fix.',
     ]),
     ('Controller', [
        'With more than one controller listed (a virtual one left by DS4Windows, ViGEm or Steam next to the real '
        'one), the game follows the controller you press buttons on instead of always reading the first one.',
     ]),
     ('Seamless co-op', [
        'Seamless co-op opens on the monitor and at the window size chosen in the Display settings, like Play.',
        'The Seamless co-op engine is the one from 1.9.8.6.',
     ]),
     ('Laptops', [
        "AMD processor with an NVIDIA card: the launcher turns off AMD's switchable-graphics Vulkan layer, which "
        'could hide the NVIDIA card ("no graphics card found").',
     ])])
NOTES['1.9.10'] = (
    lambda: _('There are two buttons now. {original} is the port you know: nothing changes in it, and your entry in Steam '
              'and your shortcuts start it as before. {beta} starts a new engine that is still being tested. Try it, and '
              'tell us with the {report} button how it runs on your PC.').format(**two_play.names()),
    [('PLAY BETA (new)', [
        'It starts a new engine for the game. It is a beta: please try it and tell us what you find.',
        'On our weakest test PC (GTX 1650, 4 GB) it was about 12 % faster than PLAY ORIGINAL at the same spot (measured '
        'against version 1.9.8.8). Other PCs can differ.',
        'The first start prepares the graphics once. That can take one to three minutes.',
        'It needs version 1.09 of the game, and 16 GB of RAM are recommended.',
        'It has online messages, bloodstains, ghosts and chalice dungeons.',
        'Co-op and invasions work, also together with players of PLAY ORIGINAL.',
        'Not in it yet: Seamless co-op and frame generation. PLAY ORIGINAL has them.',
        'It uses the same saves as PLAY ORIGINAL. The launcher backs them up before every start, and the '
        'backup from before the first start of the BETA is kept (Saves page).',
     ]),
     ('PLAY ORIGINAL', [
        'The port as it was in 1.9.9, with the same program files. Your settings, saves and mods stay as they are.',
     ]),
     ('Folder names', [
        "Fixed: when the path of the port's or the game's folder had letters that the PC's Windows does not use "
        '(Cyrillic, Polish, Arabic or Chinese ones on an English Windows, for example), the game did not start, and that '
        "failed start could delete files of the port's folder. Now a start removes nothing but its own temporary folders.",
     ]),
     ('How to report', [
        'Press Report beside the two buttons after the problem happened: it saves a zip and puts its summary in the '
        'clipboard. Post both in Help & Support on forum.bbport.de, and say what you did and what you saw. The report '
        'says by itself that it was the BETA.',
     ])])
NOTES['1.9.11'] = (
    NOTES['1.9.10'][0],  # for everyone who comes from an older version
    [('PLAY BETA', [
        'Radeon cards: the screen no longer stays black or half black, the picture no longer tears, and FSR no longer '
        'closes the game at the start.',
        # the choice, the row, the page and the view are called what the launcher calls them in the player's language
        lambda: ("Radeon cards: without tearing, the FPS stop at your screen's refresh rate, as in PLAY ORIGINAL. For "
                 'more, choose {choice} under {row} on the {page} page ({view}).').format(
                     choice=_(*dict(L.PRESENT_MODES)['Immediate']), row=_('Presentation', 'Режим показа кадров'),
                     page=_('All graphics'), view=_('Expert view')),
        'PCs with 8 GB of RAM: no more black picture or missing surfaces. PCs with 16 GB of RAM and a graphics card of '
        'up to 8 GB: PLAY BETA uses less memory.',
        'Cutscenes and texts come in the language you chose.',
        'Saves of American, Japanese and Asian copies of the game show up in PLAY BETA too.',
        'A save reaches the disk at once, so a power cut right after saving no longer destroys it.',
        'Patch files of your own that are switched on only inside the file work as with PLAY ORIGINAL.',
        "If a graphics driver cannot run AMD's FSR, PLAY BETA notices it at the start, takes another upscaler and says "
        'so, instead of closing.',
        "The first start after this update prepares the BETA's graphics once more. That can take a moment.",
     ]),
     ('PLAY BETA: picture', [
        'The big trees of the Forbidden Woods no longer vanish when you come near.',
        'Ultrawide and 16:10 screens: the world is no longer stretched.',
        "Subtitles and fades are back in the game's cutscenes with DLSS and FSR.",
        "The picture no longer shakes in Rom's lake and at the last boss of The Old Hunters.",
        'The cutscene after Rom is drawn whole, and cutscenes no longer begin with stray shapes or a stop.',
        "The game's movies run evenly at high frame rates.",
        'Motion blur, depth of field and chromatic aberration stay off everywhere when you switch them off. In some '
        'areas the BETA ignored these switches, and without an upscaler the picture could be smeared there.',
        'Enemies on patrol walk smoothly at high frame rates.',
        'Capes, coats and gowns move at high frame rates as they do at 30 FPS.',
        'With DLSS, DLAA and FSR there is no trace of the old picture after a camera cut, and a little more detail while '
        'you turn.',
        'The picture is sharp on screens with Windows scaling above 100 %.',
        'The picture is sharper when you play in a window.',
        'Field of view: the same number now gives the same picture as in PLAY ORIGINAL. For a really wider view, set it '
        "in the BETA's own menu (Insert).",
        'Subtitles go away when you skip a movie.',
     ]),
     ('PLAY BETA: controls and menu', [
        'Mouse side buttons, the number pad, key combinations and your own key for the in-game menu work.',
        'F7 switches the mouse on in the game, also when it is off on the Controls page. A mouse pointer that is not '
        'moved disappears after three seconds.',
        'The button pictures follow the device you use, in the menus and in the world.',
        'The in-game menu has ultrawide and custom picture sizes.',
        '"Skip the logos" is in the in-game menu too.',
     ]),
     ('Steam', [
        'Add to Steam is on the Play page now. It puts Bloodborne into your Steam library with its icon, cover, '
        'background and logo.',
        'Bloodborne BETA can have its own entry there. That one starts PLAY BETA; the entry Bloodborne starts PLAY '
        'ORIGINAL, as before.',
        'The game is in your library already? Press Add to Steam once more: your entry stays, with its play time, and '
        'gets the pictures. In the same window you can take a game out again.',
        'Your other games in Steam, and pictures you have chosen yourself, stay as they are.',
     ]),
     ('Mods & patches', [
        'One faulty line in a patch file of your own no longer keeps the game from starting: only that patch is left out, '
        'and Mods & patches says why.',
     ]),
     ('Saves', [
        'Some editions of the game (US, Asian and Japanese ones, for example): PLAY BETA of version 1.9.10 kept its '
        'hunters in another folder than PLAY ORIGINAL. When there are any, the Saves page lists them as "PLAY BETA of '
        'version 1.9.10", with Import.',
     ]),
     ('Desktop shortcuts', [
        'They work whatever your port folder is called: a $, a ` or letters of another alphabet in its name broke them.',
     ])])
NOTES['1.9.12'] = (
    NOTES['1.9.10'][0],  # for everyone who comes from an older version
    [('PLAY BETA', [
        'Trees no longer vanish while you turn the camera (Fishing Hamlet, Forbidden Woods).',
        'PCs with 8 GB of RAM and a Radeon card: no more moments with a black or one-colour picture.',
        'Radeon cards: FSR takes about 500 MB less memory.',
        # the rows and the page are called what the launcher calls them in the player's language
        lambda: ('With "{row}" on, the FPS come closer to your screen\'s refresh rate: 162 instead of 157 at 165 '
                 'Hz.').format(row=_('Variable refresh rate (VRR)', 'Переменная частота (VRR)')),
        lambda: ('New row "Rebirth" in the Doll\'s menu: lower attributes and get the Blood Echoes back. "{row}" on '
                 'the {page} page switches it on.').format(  # the row's name is what stands before its colon
                     row=_(*dict(tweak[:2] for tweak in L.TWEAKS)['rebirth']).replace('：', ':').split(':')[0].strip(),
                     page=_(*dict(L.NAV_SIMPLE)['gameplay'])),
        'New row "Monitor" in the in-game menu (Insert) when you have more than one screen.',
     ])])
NOTES['1.9.13'] = (
    NOTES['1.9.10'][0],  # for everyone who comes from an older version
    [('PLAY BETA', [
        'The camera stays close to a running hunter, as in PLAY ORIGINAL. Before, it trailed behind like on a rubber '
        'band.',
        'New row "Camera" in the in-game menu (Insert), page Game: "Close", or "Soft, as on the PS4" if you liked it '
        'before.',
        # the option is called what the launcher calls it in the player's language
        lambda: 'With "{option}" on, small lights no longer flash on the floor.'.format(
            option=_(*dict(effect[:2] for effect in L.EFFECTS)['effect_ssr'])),
     ])])



class NewsPanel:
    """Over the whole window below the title bar, like the setup guide: a card with the version's notice
    and changes. Continue (Enter / Esc) closes it; it counts as seen once shown."""

    def __init__(self, app, version):
        self.app, tk, ttk, px = app, app.tk, app.ttk, app.px
        notice, sections = notes(version)
        self.frame = tk.Frame(app.root, bg=theme.DEEP)
        top = app.titlebar_height() if hasattr(app, 'titlebar_height') else 0
        self.frame.place(x=0, y=top, relwidth=1, relheight=1, height=-top)
        self.frame.lift()
        card = tk.Frame(self.frame, bg=theme.CARD, highlightthickness=1, highlightbackground=theme.BORDER_STRONG)
        card.place(relx=0.5, rely=0.5, anchor='center', width=px(760), relheight=0.88)

        head = tk.Frame(card, bg=theme.CARD)
        head.pack(fill='x', padx=px(28), pady=(px(24), px(10)))
        tk.Label(head, text=_("WHAT'S NEW"), bg=theme.CARD, fg=theme.GOLD, font=(theme.HEAD, 9)).pack(anchor='w')
        tk.Label(head, text=_('Version {}').format(version), bg=theme.CARD, fg=theme.TEXT_STRONG,
                 font=(theme.HEAD_BOLD, 19)).pack(anchor='w')

        bar = tk.Frame(card, bg=theme.CARD)
        bar.pack(side='bottom', fill='x', padx=px(28), pady=(px(12), px(22)))
        ttk.Button(bar, text=_('Continue'), style='Accent.TButton', command=self.close).pack(side='right')
        page = L.BETA_PAGE if L.BETA else L.RELEASES_PAGE
        ttk.Button(bar, text=_('Full notes on GitHub'), command=lambda: L.webbrowser.open(page)).pack(
            side='right', padx=(0, px(8)))

        if notice:
            box = tk.Frame(card, bg=theme.SURFACE, highlightthickness=1, highlightbackground=theme.GOLD)
            box.pack(fill='x', padx=px(28), pady=(0, px(12)))
            tk.Label(box, text='ⓘ  ' + _('Important'), bg=theme.SURFACE, fg=theme.GOLD_LIGHT,
                     font=(theme.BODY_SEMI, 10)).pack(anchor='w', padx=px(14), pady=(px(10), 0))
            tk.Label(box, text=notice(), bg=theme.SURFACE, fg=theme.TEXT, font=(theme.BODY, 10), justify='left',
                     wraplength=px(656)).pack(anchor='w', padx=px(14), pady=(px(4), px(12)))

        body = tk.Frame(card, bg=theme.CARD)
        body.pack(fill='both', expand=True, padx=(px(28), px(12)))
        text = tk.Text(body, bg=theme.CARD, fg=theme.TEXT, relief='flat', bd=0, highlightthickness=0, wrap='word',
                       font=(theme.BODY, 10), padx=0, pady=0, cursor='arrow', spacing1=px(2), spacing3=px(4))
        scroll = ttk.Scrollbar(body, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        text.pack(side='left', fill='both', expand=True)
        text.tag_configure('section', font=(theme.BODY_SEMI, 11), foreground=theme.GOLD_LIGHT,
                           spacing1=px(10), spacing3=px(4), rmargin=px(16))  # clear of the scroll bar
        text.tag_configure('item', lmargin1=px(4), lmargin2=px(20), rmargin=px(16))
        for index, (section, items) in enumerate(sections):
            text.insert('end', ('\n' if index else '') + _(section) + '\n', 'section')
            for item in items:
                text.insert('end', '•  ' + (item() if callable(item) else _(item)) + '\n', 'item')
        text.configure(state='disabled')  # read only (still scrolls and selects)

        for key in ('<Escape>', '<Return>'):  # on the panel, which has the focus: the launcher's own stay
            self.frame.bind(key, lambda _e: self.close())
        self.frame.focus_set()
        app.app['seen_version'] = version  # shown: not again at the next start, whatever closes it

    def close(self):
        self.frame.destroy()
        self.app.news_panel = None
        self.app.collect()  # the seen version saved now, not only when the launcher closes
        self.app.refresh_status()
