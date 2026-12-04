# Reference Director V4 — auditoria inicial e plano de evolução

Data: 2026-12-03. Base: feat/semantic-story-vision. Branch de trabalho: feat/reference-director-v4.

## Escopo e evidência
Comparação do GitHub: base semântica 246 commits à frente de main, 215 à frente de feat/ai-editor-v3, zero atrás de ambas. Este relatório é uma inspeção estática inicial dos módulos abaixo, não uma certificação funcional. O arquivo não existia na base. Nenhum teste foi executado nesta sessão; não houve acesso às mídias reais ou ao ambiente Windows do usuário. A documentação semantic-vision.md registra smoke anterior em vídeo preto e bloqueio do FFprobe pelo Windows em dois testes, não validação audiovisual de casamento.

## Inventário
| Componente | Estado observado | Evidência / lacuna |
|---|---|---|
| Media Bin e cache | Existente | core/media_library.py e core/batch_visual_analysis.py constam na branch; documentação descreve fingerprints e reuso. Validar integração. |
| Scene Detection | V1 existente | media/visual_analyzer.py:13,194; core/reference_pipeline.py:90–100 usa threshold 0.28. Avaliar falsos cortes por flash/movimento e transições graduais. |
| Music DNA | Parcial | media/music_analyzer.py:87–232 mede RMS em 100 ms, picos, tempo estimado, oito blocos de energia; não é beat tracker dedicado. |
| Reference DNA | Parcial | editor/reference_style.py e core/reference_pipeline.py:90–152 extraem ritmo de cortes e energia; não há demonstração nesse caminho de análise de semântica por fase, linguagem de áudio e movimentos da referência. |
| Story Director | Existente | core/reference_story_director.py:221,354,392,451; slots, pools, limites de repetição e fallback cronológico. |
| Motion Gate | Existente | core/best_shot_selector.py:31–88 rejeita internal_whip com confiança >=0.42 e riscos visuais; core/wedding_assembly.py:55–125 usa limites seguros. Não duplicar. |
| Visão semântica | Existente com limites | docs/semantic-vision.md descreve CLIP local, dois frames por shot, embeddings e cache; não prova identidade/ações temporais, nem precisão em casamento. |
| Ending Director | Existente | core/ending_director.py; core/wedding_assembly.py:409–429 reserva encerramento e considera frase final. |
| Mixagem | Parcial | core/wedding_assembly.py:281–304 define áudio de origem por evidência/slot; renderer/multisource_renderer.py:395–420 usa ganho fixo 0.40/0.34, ducking e fade fixos. |
| Timeline e exportação | Existentes | app/widgets/timeline_widget.py, app/windows/review_window.py, renderer/multisource_renderer.py presentes. Validar persistência, edição e equivalência com exportação antes de decidir OTIO. |
| Quality Control autônomo | Não confirmado | Investigar árvore completa e chamadas de produção antes de concluir ausência. |
| Perfil 15 anos | Não confirmado | Auditar profiles/catalog.py, deliverables e roteamento efetivo. Não presumir que selecionar perfil significa narrativa inteligente. |

## Hipóteses prioritárias a testar
- Cortes curtos: core/wedding_assembly.py:369–381 usa média da referência com piso de 500 ms; 432–465 aplica durações individuais e pode truncar o último trecho do corpo. Verificar distribuição por fase, material disponível e timing final; não impor piso universal.
- Chicotes: já existem filtros de movimento. Verificar se expansão de trechos (307–345), slow motion e render preservam os limites seguros. Testar chicote interno, bordas, pan intencional e falhas de cache.
- Repetição: slots têm limites e fallback; verificar se preenchimento, expansão e encerramento mantêm restrições globais por intervalo, mídia e similaridade semântica. Penalizar sem eliminar diversidade útil.
- Trilha: ganho musical fixo é redução mesmo sem voz, e sidechain usa threshold 0.018, ratio 10. Hipótese, não diagnóstico confirmado do vídeo do usuário. Verificar o áudio final com material real, silêncio, ruído e fala efetiva; não usar mera presença de stream como prova de diálogo. Não aplicar normalização/ducking excessivos ou fade arbitrário.
- Narrativa: semântica por frames e referência baseada em ritmo são insuficientes para comprovar aprendizado de linguagem audiovisual. Medir continuidade, protagonismo, fala, clímax e final. Registrar incerteza e falta de material.

## Ordem de implementação
1. Reproduzir baseline e criar testes de regressão/fixtures; inventariar chamadas, schemas, dependências, status e logs de render. Guardar métricas por projeto.
2. Music DNA V2: avaliar tracker de onsets/beats/downbeats, tempo variável e estrutura musical local; manter fallback identificado; versionar cache, preservar cancelamento e compatibilidade. Corrigir mixagem com envelope baseado em fala comprovada e ganho configurável. Testar silêncio, música sem voz e diálogo.
3. Scene Detection V2 + Motion Gate: melhorar detecção e confiança com casos reais e sintéticos; verificar duração e margens em toda a pipeline. Nunca duplicar módulos existentes.
4. Reference DNA V4: ampliar o perfil existente com distribuição de duração por fase, sinais semânticos temporais, ritmo relativo a frases, áudio e transições; transferir linguagem, não conteúdo nem timestamps.
5. Global Edit Planner: otimizar em conjunto orçamento, diversidade, continuidade, qualidade, encaixe musical e encerramento; emitir razões e restrições; preservar decisões do usuário e intervalos originais.
6. Timeline: validar edição não destrutiva, recuperação de trechos, undo/redo, sincronização e exportação; considerar OTIO somente se trouxer benefício comprovado.
7. QC: verificar plano e render real (duração, integridade, áudio, repetição, movimento, continuidade e final); autocorreção limitada, determinística e reversível; reportar falhas e não inventar conteúdo.
8. Generalizar perfil 15 anos após validar o casamento; protagonistas, família, valsa, festa e final devem ter regras próprias. Preservar outros perfis.

## Critérios de aceite
- Nenhuma regressão em importação, revisão, exportação ou perfis existentes; sem edição destrutiva ou alteração de UI nesta fase.
- Testes unitários e integração, com resultados reais (falhas/skip explícitos); fixture sintética não substitui avaliação com casamento real.
- Cada trecho respeita limites da fonte e segurança; timeline consistente com exportação; repetição justificada; final reservado e coerente quando houver material.
- Música mantém volume planejado sem diálogo e reduz somente em segmentos com evidência real de fala; verificar pico, clipping e níveis medidos.
- Comparar baseline e V4 no mesmo conjunto de brutos, referência e música; relatar duração, distribuição de takes, violações, pontos musicais e avaliação humana.

## Validação local recomendada
Executar no ambiente virtual existente, sem reinstalar dependências automaticamente:
```powershell
python -m unittest discover -v
python -m compileall -q app core editor media profiles renderer transcription tests tools
python -m pip check
```
Se FFprobe/FFmpeg for bloqueado, registrar o erro e não contornar controles de segurança do Windows. Não afirmar que os testes foram aprovados antes de executá-los.

Próximo incremento: baseline e Music DNA V2 / política de mixagem, condicionado à auditoria das chamadas e regressões existentes. Não fazer merge na main.


## Progresso de implementação nesta branch

- Mixagem: ganho musical padrão aumentado, sidechain condicionado à fala transcrita, compressão menos agressiva, limitador final. Teste de loudness e áudio real ainda necessário.
- Music DNA: ataques medidos em janelas curtas, estimativa de pulso com confiança e mudanças sustentadas de energia. Não inventa compasso/downbeat; rastreamento preciso e tempo variável ainda não validados.
- Scene Detection V2: valida excursões breves de brilho por comparação de três amostras reais em escala de cinza; descarta apenas pares com retorno visual semelhante. Limite de 40 pares por arquivo, preserva cortes em caso de erro. Dissolves e movimento complexo continuam lacunas.
- Seleção: gate técnico no diretor de referência, bloqueio de sobreposição no mesmo asset, fallback quando pool semântico acaba, reserva do encerramento sem sobreposição.
- Reference DNA: análise local de até 18 cenas de referência, com três frames por cena usando CLIP existente, cache por modelo, evidência de cadência por slot somente com duas ou mais amostras. Usa a cadência medida em durações da montagem. Não prova ações, identidade ou narrativa completa.
- Controle de qualidade estrutural: análise de limites fonte, duração, sobreposição, chicotes, timeline, encerramento e metadados do MP4. Salva analysis/assembly_quality.json antes/depois de renderizar. Falhas estruturais impedem aprovação automática. Probe indisponível é registrado, não equivale a sucesso de validação de MP4.
- Testes adicionados para flashes, seleção técnica, sobreposição, semântica de referência, música e controle estrutural. Ainda não executados nesta rodada.

Permanecem pendentes: compreensão temporal robusta, otimização global de orçamento por fase, timeline multitrack/editabilidade e equivalência export, autocorreção editorial com avaliação visual do render, perfil independente de 15 anos e validação integrada em Windows e com mídias reais. Não há merge até revisão final.


### Rodada seguinte: orçamento narrativo e revisão

- Global Edit Planner: fit_story_budget distribui reduções entre fases, mantém a ordem narrativa e procura preservar ao menos um take por fase quando o orçamento permite. Não sacrifica simplesmente toda a parte final ao atingir a duração alvo.
- Timeline: novos projetos multi-vídeo recebem um segmento editável por take montado; remover/restaurar usa o mecanismo existente. As coordenadas correspondem ao MP4-base, e o mapa das fontes originais continua em wedding_assembly_plan.json.
- Review/export: ambos resolvem review_source_path quando presente, evitando aplicar cortes da montagem sobre a primeira câmera original.
- Autocorreção limitada: reconstitui posições e durações derivadas de intervalos válidos; não altera os intervalos de origem nem inventa mídia. Registra automatic_repairs antes da validação.
- Testes de regressão adicionados em tests/test_global_edit_planner_v4.py, ainda não executados.

Limites: não há substituição/reordenação de fontes brutas diretamente pela UI nesta rodada; a revisão ainda usa o MP4-base. Autocorreção visual/editorial, reconhecimento temporal, perfil de 15 anos e validação real permanecem pendentes. A branch de desenvolvimento continua única, sem merge.


### Cinematic Effects Director V1

- Automatic sparse warm/cool/monochrome accents require measured reference chroma/temperature or a conservative style preset; natural remains default. Existing automatic slow motion remains available.
- Review toolbar Editar take / efeitos exposes natural, monochrome, warm, cool, soft, grain, white-fade light effect and fade; normal/auto/slow/ramp speed.
- Speed ramp is a continuous 0.6x to 1x time map, music-priority clips only, at least 59 FPS, preserving planned output duration. Slow motion requires at least 47 FPS. Dialogue and reserved ending protected from manual speed changes.
- White fade is an approximation of light leak, not an optical overlay. No automatic inference of LUT, grain, ramp or cross-dissolve from reference. Manual revision rerenders original clips and retains previous base; pending manual removals must be restored first.
- Six regression tests added; full Windows suite and real media verification pending. No merge.


### Color Matching Director V1

- Separate technical correction from creative look; match sampled near-neutral pixels in final selected takes, grouped by narrative phase and light band, with conservative bounds and no correction without sufficient evidence.
- Three sampled frames per selected take, cached by source fingerprint and time interval; does not rerun CLIP or invalidate its cache.
- Review button Color Director: all takes, same verified camera ID or same source file, same narrative block, selected take. Temperature, tint, exposure/brightness, contrast, saturation; auto match on/off; preserve or override existing look. Manual corrections use absolute slider values, not cumulative filters.
- Source files preserved. New preview rendered from original cuts; requires no pending manual removals. No live GPU preview or guaranteed camera calibration. Same camera across files requires existing explicit camera ID; otherwise scope is same file.
- Seven additional unit tests added. Real-media validation and full Windows regression run remain pending. Do not merge until validated.


### Editorial correction V5 — real wedding regression

The Bruna/Everton 60-second plan used 44 takes, 13 source assets, and a 517 ms reserved ending. Section budgets diverged substantially from output. V5 is limited to semantic wedding teasers/trailers. It allocates duration per actual semantic section, reserves the ending first, caps source reuse, rejects high-similarity compositions using existing embeddings, avoids repeated vow shots, and allows bounded extensions within safe handles. It reports shortfalls instead of fabricating chapter labels or filling the duration at any cost. Existing CLIP candidate cache remains compatible. Reference analysis now samples up to 48 scenes and excludes sub-500 ms detections from semantic cadence; reference order is learned only when evidence covers major chapters. Otherwise the preset chapter order is explicit. Musical boundary adjustments prefer nearby phrases at chapter boundaries and preserve minimum take lengths. Editorial review checks decisions before and after rendering and records warnings separately from structural validity; it is not a multimodal human-quality critic. Candidate rejection reasons are persisted without weakening technical gates. Full films and other profiles retain their existing paths; debutante reference cadence wiring corrected. Eight regression tests added; Windows suite and real wedding output remain unverified. Missing original reference MP4 and complete candidate batch prevent validation of discarded footage, actual reference sequence and threshold accuracy. No merge.
