# CS Dash — Fase 3 / proposta para revisão
Status: **NÃO IMPLANTADO**. Base: 05943095ab643c4dd39ce7470b19577d5967003a.
Projeto Supabase: syecwttpsvrmhdvinjmt. Schema wpp. Conta validada: act_388021709289112.
Não executar nenhuma instrução de implantação sem aprovação explícita.

## Evidência e limites
A V2.2 teve 139 testes aprovados na VPS, cinco anúncios auditados (dois ativos, três pausados), 64 requisições sem erros registrados. As cinco capas tiveram download e validação independentes; quatro recuperadas por thumbnail_width/height=1080 e biblioteca adimages (duas imagens originais por criativo, 1080x1920 e 1080x1080). Não houve upload. Amostra não comprova cobertura de vídeos/carrosséis ou de toda a conta. Métricas de reprodução não comprovam que a mídia original seja vídeo. Não confundir resultado Meta com vendas CRM.

## Arquitetura
n8n (workflow novo, inativo) -> worker Python privado -> Meta Graph v25.0, Supabase REST e Storage.
O worker usa funções de classificação e categorização da V2.2; o transporte é substituído deliberadamente por HTTP/TLS sem redirects automáticos, sem proxy ambiental, com DNS validado e conexão por IP para mídia. Nenhum código da POC base ou frontend é alterado.
O novo workflow orquestra lotes. Pillow e o transporte restritivo rodam no worker; não pressupor Python/Pillow ou Execute Command no container n8n. O worker requer serviço próprio no mesmo segmento privado, sem porta publicada. O endpoint proposto meta-creatives-worker:8080 NÃO existe ainda. Usar TLS/mTLS no tráfego interno se a rede não for dedicada e confiável. A API de gestão do worker exige uma credencial separada, não o token Meta. Provisionar os segredos posteriormente por mecanismo aprovado; não exportar credencial n8n em texto, não incluir em imagem Docker e não imprimir em logs. A credencial Meta validada pode ser reutilizada, mas não há passagem automática dela do n8n ao Python.

## Dados complementares (SQL em sql/, fora de supabase/migrations)
- meta_creative_catalog: chave conta/criativo; formato estrutural, configuração automática/múltipla, evidências e metadados sanitizados.
- meta_creative_objects: conta + SHA-256 do conteúdo, MIME/dimensões/bytes e caminho permanente.
- meta_creative_assets: catálogo -> ativos, preview ou vídeo, hash Meta, ID de vídeo, rótulos dos ativos; vários formatos preservados; preferido para ranking.
- meta_creative_ad_observations: conta/anúncio/criativo e primeira/última observação. Não inventar validade histórica. A associação observada agora NÃO prova que o criativo era o mesmo no período do insight. Frontend futuro deve identificar explicitamente essa limitação.
- meta_creative_metrics: chave conta/anúncio/início/fim/atribuição. Métricas complementares e ações, breakdowns e versão observada. Reach/frequency exatos para a janela, não somar entre anúncios ou dias. Períodos sobrepostos não são somáveis. CTR/CPC devem ser recalculados com numerador/denominador compatíveis, não média simples. Campos base de gasto, impressão, leads e compras continuam em meta_ads_insights; arrays originais de ações são necessários para auditoria. Atribuição omitida explicitamente e marcada api_default_unverified; não afirmar uma janela padrão.
- meta_creative_jobs: fila com lease, retry, tentativas e deduplicação por conta/anúncio/janela.
- meta_creative_discovery: checkpoint do cursor da descoberta por janela, com paginação limitada. Cursor não é URL; não persistir paging.next.
RPCs de seed (leitura da tabela existente), enqueue, claim, finish, refresh, expire e counts; nenhuma escrita em meta_ads_insights. O seed local só considera intervalos completamente contidos e entrega com impressões ou gasto. A descoberta Meta usa time_range explícito, inclusive períodos com lacunas no banco.

## Storage e segurança
Bucket privado meta-ads-covers, caminho conta/primeiros-2-dígitos-sha/sha.ext; SHA-256 do conteúdo, não confundir com hash Meta. Mesmo binário na mesma conta reutiliza caminho. Os uploads são idempotentes pelo hash, podendo retransmitir bytes. A preferência por imagens originais verticais é provisória; guardar também quadradas e rótulos de assets para futura escolha por posicionamento. Mínimo 300 px na menor dimensão para preferida, não implica qualidade editorial. Imagens inferiores podem ser preservadas como preview não preferido; não promovê-las como capa definitiva. GIF animado não suportado nesta revisão; registrar falha, sem inventar thumbnail. Assets de vídeo registram ID; não baixar vídeo completo.
Validação: HTTPS, hosts de mídia permitidos, portas 443, sem userinfo, resolução DNS fail-closed e IP público fixado com verificação TLS/SNI, 3 redirects no máximo, limite 20 MiB, 25 MP, 10.000 px por eixo, MIME coerente com Pillow, verify + load. Bearer somente no host Graph; service key somente Supabase. Não armazenar URLs assinadas em tabelas; redigir URLs dos textos. Resposta HTTP do worker só retorna contagens ou classe de erro.
RLS: tabelas novas sem acesso anon/authenticated, somente service_role; bucket privado sem nova policy de leitura. Antes de aplicar, verificar RLS e grants reais, policies já existentes em storage.objects (inclusive policies amplas), exposição do schema wpp e permissões do service_role. Nunca fornecer service_role ao navegador. A integração de leitura futura exige validar a sessão usada por wppClient e o modelo real de autorização do dashboard; depois criar policy restritiva ou serviço que gera URLs assinadas com TTL. Não abrir bucket publicamente por conveniência.

## Backfill e incremental
1. Após homologação de migration em ambiente isolado, verificar worker com gate desligado e testes locais. Revisar credenciais, versão n8n, rede e RLS. Nenhuma execução nesta entrega.
2. Piloto explícito com 17/06/2026–26/11/2026 como janela de auditoria, no máximo 3 jobs por execução (5 máximo). Janela ampla gera snapshot dessa janela, não série diária. Para série diária, usar janelas diárias independentes desde 17/06; se precisar de cobertura mensal, definir janelas disjuntas. Nunca somar métricas não aditivas.
3. Repetir a mesma janela manualmente até discovery_completed=true e fila sem pending/retry/leased; inspecionar failed e tentar novamente só após diagnóstico. Não marcar conclusão com base no fim da paginação apenas. O checkpoint é persistido após enqueue, portanto repetição é segura. O seed lê dados existentes, mas descoberta Meta cobre lacunas quando API fornecer dados. Priorizar amostra ativa, pausada, vídeo, carrossel e ativos repetidos.
4. Incremental proposto a cada 30 min: ontem e anteontem, três jobs por janela; reabre done após 12h e atualiza descoberta. Ajustar janela e frequência após medir limites da conta. Revisões de atribuição mais tardias necessitam janela de reconciliação adicional (ex. 7 ou 28 dias, conforme configuração real); não assumir que 2 dias bastam. Monitorar fila de dias anteriores: backfill/manual ou scheduler adicional aprovado. Não alterar periodicidade do Insights existente.
5. Limites: 120 requisições HTTP por execução contando Graph, Supabase, mídia, redirects e retries; orçamento interno 215s e hard timeout 240s no subprocesso do worker. 2 páginas por ciclo de descoberta, checkpoint; breakdowns 2 páginas e status partial se truncados. Uma instância privada/single worker neste desenho, sem concorrência; leases de 10 min, max 5 tentativas, expiração e retry progressivo. Processo morto deixa lease para recuperação. O contador não é limite de todas as tentativas de conexão DNS/TCP; hard timeout protege o processo.

## Arquivos e execução de teste (somente após revisão)
collector.py — candidato de sincronização; sem --apply imprime plano sem rede/escrita; --apply também exige CS_META_ENABLE_WRITES=yes.
worker_http.py — servidor privado proposto; não iniciar agora.
workflow_n8n_PROPOSTA.json — importável em princípio, active=false, sem credential IDs; binding Header Auth pendente.
sql/01_migration_PROPOSTA.sql e 02_rollback_PROPOSTA.sql — não ficam na pasta de migrations automática.
requirements.txt; Dockerfile.review (build opcional, não executado); test_phase3.py.
Comandos de teste offline, na raiz do checkout isolado com dependências já instaladas:
    python -m py_compile scripts/meta-creatives-phase3/collector.py scripts/meta-creatives-phase3/worker_http.py scripts/meta-creatives-phase3/test_phase3.py
    python scripts/meta-creatives-phase3/test_phase3.py
    python scripts/meta-creatives-audit/test_audit_static.py
    python scripts/meta-creatives-phase3/collector.py --since 2026-06-17 --until 2026-11-26
Não executar --apply ou o servidor sem autorização. Variáveis futuras: META_ACCESS_TOKEN, META_AD_ACCOUNT_ID, CS_META_SUPABASE_SERVICE_KEY, CS_META_WORKER_AUTH, CS_META_ENABLE_WRITES (ausente por padrão). Usar ambiente do worker, nunca VITE_.
Workflow: importar somente após aprovação, confirmar versão/nós, associar Header Auth Authorization: Bearer <segredo próprio do worker>. Nunca usar token Meta como segredo do worker. URL é um hostname interno proposto. O workflow inativo não deve ser executado manualmente antes da validação.

## Rollback
Desativar SOMENTE o workflow novo, interromper worker, aguardar ou recuperar leases, exportar dados das sete tabelas e inventário de arquivos. Remover objetos/bucket com Storage API somente após autorização explícita (não apagar storage.objects por SQL). SQL de rollback bloqueia se bucket/objetos ainda existirem ou leases ativos; drop sem CASCADE das tabelas/funções novas. Preservar todas as tabelas/automação atuais, CAPI, CTWA, Instagram, ERP e releases. Rollback destrutivo requer backup aprovado.

## Riscos e bloqueios de homologação
- SQL não executado, verificar DDL no PostgreSQL de teste e contratos PostgREST/RPC; nenhuma migration automática.
- Worker/JSON não importados no n8n; validar versão instalada e integração de rede privada. Não há serviço worker implantado.
- Testes de nova implementação precisam de execução Python real; a aprovação de 139 testes vale somente para a V2.2 anterior. Não é aprovação de produção.
- Upload + DB não são transação única: falha pode deixar objeto órfão ou dados parciais, reexecução recupera por chave; precisa relatório de reconciliação antes de produção. Preferência de capa pode ficar momentaneamente vazia após falha de escrita. Uma instância apenas, evitar múltiplos workers/CLI simultâneos.
- Histórico de criativo não é reconstruído por API atual. Filtros do frontend e RLS de leitura precisam etapa própria.
- Validar vídeo verdadeiro/carrossel, originais removidos, rate limit, campo inválido, duplicação, lease vencido, paginação e janelas de atribuição. Classificação por campos estruturais não garante formato entregue por placement. Os rótulos dos ativos e regras configuradas são preservados, mas ainda não são um mapeamento completo do que efetivamente foi entregue por placement.
- Consultas de metadados agrupadas podem falhar em criativos fora da amostra; fallback por campo em HTTP 400/code 100 foi implementado, mas exige teste real. Métricas e segmentações podem retornar incompatibilidade ou ausência; não assumir zero. A métrica actions[video_view] é preservada como video_view_reported, definição de 3s ainda a confirmar.
- Logs/monitoramento operacional: contagens e status persistidos na fila; erros são sanitizados por classe e não detalham cada causa. Antes de produção, definir alertas, SLO, orçamento Meta e retenção.
- Revisar digest da imagem base e dependências fixadas antes de deploy.
