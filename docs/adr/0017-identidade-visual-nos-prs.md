# 0017 — Identidade visual do Hermes nos PRs

**Contexto.** Os devs leem o Hermes no GitHub, não no Actions. Os PRs abertos pelo Hermes
traziam texto simples ("_Aberto pelo Hermes._"), e o relatório do CI só aparecia no resumo do
job, que pouca gente abre. Numa ferramenta corporativa, quem fala e para qual organização
precisa ficar claro, e o que se espera do dev precisa saltar aos olhos.

**Decisão.**
- **Mesma identidade em tudo que o Hermes escreve** (`domain/branding.py`, `services/pr_texts.py`):
  cabeçalho com ícone, "Hermes · <título>" e a organização; alertas do GitHub (`> [!NOTE]`,
  `[!IMPORTANT]`, `[!WARNING]`, `[!CAUTION]`, `[!TIP]`) para o que o dev precisa fazer;
  tabelas curtas e detalhes técnicos recolhidos (`<details>`); rodapé com versão do engine,
  organização, link da execução e da documentação. Vale para promoção, candidata, produção,
  rollback, aviso de PR substituído, resumo do job e comentário do PR.
- **Organização configurável** no `hermes-org.yml`, bloco `identidade` (`nome`, `icone`,
  `documentacao`). Sem bloco, vale o nome da org no GitHub e o ícone do engine
  (`assets/hermes-icon.png`, servido da tag da versão em uso).
- **Comentário do relatório no PR.** Novo comando `hermes comment`, num passo separado do
  workflow reutilizável, depois do `hermes ci`: cria ou atualiza um único comentário
  (marcador `<!-- hermes:relatorio -->`) com veredito, bloqueios e como corrigir, avisos, gates
  e, recolhidos, plano, versões e informações. Usa o `HERMES_TOKEN`; o token de escrita nunca
  fica no passo que roda o código do PR. Falha ao comentar só avisa: nunca reprova o check.

**Consequências.**
- O comentário aparece com o autor do token (`HERMES_PAT`). Com uma conta de serviço chamada,
  por exemplo, `hermes-bot`, ou com a GitHub App do roadmap, o autor passa a ser o próprio
  Hermes.
- PRs de fork não recebem comentário (o GitHub não entrega segredos a eles); o resumo do job
  continua lá.
- O GitHub limita corpo de PR/comentário a 65.536 caracteres: o texto é truncado com aviso.
