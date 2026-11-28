# 0003 — Governança lida da branch base

**Contexto.** Se o CI lê a config do head do PR, o próprio PR pode afrouxar o gate que o
avalia: baixar o nível, desligar um check ou adicionar um waiver para si mesmo.

**Decisão.** Em PRs, `hermes.yml`, `waivers.yml` e a política vêm do commit **base**. O head só
é comparado contra eles: afrouxamento, auto-waiver e alvo removido com arquivos ainda
presentes geram achados de política.

**Consequências.** Mudar a governança exige um PR próprio, mergeado antes. Waivers entram
sozinhos, revisados.
