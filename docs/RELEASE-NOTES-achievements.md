# Release notes: Bloodborne PC 1.9.8.9 with Recomp Achievements

(Texto em português mais abaixo.)

## English

Unofficial fork of [Supermedo/bloodborne_pc](https://github.com/Supermedo/bloodborne_pc) 1.9.8.9 that adds
**Recomp Achievements** for [RecompLauncher](https://recomplauncher.com).

**What is new**
- The game's 39 trophies (the platinum is left out: finishing the list is "Mastered") are sent to RecompLauncher
  as achievements, with the official names and descriptions. The 6 trophies of The Old Hunters are bonus
  achievements.
- Trophies you already had are kept, but do not count for the ranking.
- With any of the port's cheats on, unlocks count as Casual.
- When RecompLauncher shows its own toast, the game's own trophy pop-up stays hidden.
- Outside RecompLauncher nothing changes: the port's Achievements page and `trophies.log` work as before.
- `recomplauncher.json` is included, so RecompLauncher can find the game folder and start the game.

**Everything else is the original port.** No game files are included: you need your own decrypted dump of
Bloodborne, version 1.09, any retail edition. This project is not affiliated with Sony Interactive Entertainment or
FromSoftware.

**Known limits**
- This package has no NVIDIA DLSS support (the DLSS bridge needs Visual Studio and is not built here). FSR and
  everything else work as in the original.
- To check the achievements without RecompLauncher, see [docs/ACHIEVEMENTS.md](docs/ACHIEVEMENTS.md)
  (`RL_ACH_TEST`).

**Files**
- `BloodbornePC-v1.9.8.9-Windows-x64.zip`: the program. Unpack it, start `Bloodborne.exe` or
  `Play Bloodborne.exe`.
- `fsr4vk-v0.4.3-amdfix-src.zip`: the corresponding source of the FSR 4 part, published with the program because of
  its license.

Source code: this repository. License: GNU GPL, as the original port. Credits: see the README.

## Português

Fork não oficial de [Supermedo/bloodborne_pc](https://github.com/Supermedo/bloodborne_pc) 1.9.8.9 que adiciona
**Recomp Achievements** para o [RecompLauncher](https://recomplauncher.com).

**O que há de novo**
- Os 39 troféus do jogo (a platina fica de fora: terminar a lista já dá "Mastered") são enviados ao RecompLauncher
  como conquistas, com os nomes e as descrições oficiais. Os 6 troféus de The Old Hunters são conquistas bônus.
- Os troféus que você já tinha são mantidos, mas não contam para o ranking.
- Com qualquer trapaça do port ligada, as conquistas contam como Casual.
- Quando o RecompLauncher mostra o aviso dele, o pop-up de troféu do jogo fica escondido.
- Fora do RecompLauncher nada muda: a página de Conquistas do port e o `trophies.log` funcionam como antes.
- O `recomplauncher.json` vai junto, para o RecompLauncher achar a pasta do jogo e iniciá-lo.

**O resto é o port original.** Nenhum arquivo do jogo vem junto: você precisa do seu próprio dump decriptado do
Bloodborne, versão 1.09, de qualquer edição de varejo. Este projeto não tem relação com a Sony Interactive
Entertainment nem com a FromSoftware.

**Limites conhecidos**
- Este pacote não tem suporte a NVIDIA DLSS (a ponte do DLSS precisa do Visual Studio e não é compilada aqui). O FSR
  e o resto funcionam como no original.
- Para testar as conquistas sem o RecompLauncher, veja [docs/ACHIEVEMENTS.md](docs/ACHIEVEMENTS.md) (`RL_ACH_TEST`).

**Arquivos**
- `BloodbornePC-v1.9.8.9-Windows-x64.zip`: o programa. Extraia e abra o `Bloodborne.exe` ou o
  `Play Bloodborne.exe`.
- `fsr4vk-v0.4.3-amdfix-src.zip`: o código-fonte correspondente da parte do FSR 4, publicado junto por causa da licença.

Código-fonte: este repositório. Licença: GNU GPL, como o port original. Créditos: veja o README.
