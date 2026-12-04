# GLORIA 060: hipóteses e execução no WLVDB

O adaptador preserva as 164 regiões e os 120 setores nativos do GLORIA 060.
A presença dos scripts não certifica uma execução real: esta exige os arquivos
anuais oficiais, os recibos do cálculo nativo e a importação verificada no painel.
Uma fixture sintética valida interfaces, mas nunca é publicada como GLORIA real.

## Fontes efetivamente conferidas

- [ReadMe oficial 060](https://docs.google.com/spreadsheets/d/1E0zuQFqokX_kYmU7HbhLvaYOp-wefIZp/edit),
  SHA-256 `8840c91ec3d694706fc179c95d73de094beb4ba5f6f1c45927f631804be87134`.
  A [cópia compartilhada na raiz de latest_releases](https://drive.google.com/file/d/1Tr0A-MoSyg3W--aJjSnivZP2SWbMtBXZ/view)
  é byte-idêntica ao catálogo já conferido.
- [Notas oficiais 060, revisão atual compartilhada pelo IELab](https://drive.google.com/file/d/16jbdtWTrIEANls8eDTfprFPKuRhTbTMk/view),
  SHA-256 `fe40c3a4d1a1a7671bb19e3f3a7864e81bdaee501eec70d9cb72238b71e13384`,
  22.455.300 bytes e 35 páginas, na raiz de latest_releases.
  O item ii de “Deposited files”, página 6 do PDF, informa milhares de USD
  correntes. As notas substituem a documentação técnica antiga.
- A [revisão anteriormente conferida](https://drive.google.com/file/d/1GYb--MiNV2tjvpD5edrWDHQIAE9vrqYe/view)
  permanece na proveniência com SHA-256
  `7185ef5f57e6a612cc70a1bcea4b827dc68ab5211df3631f067837b358e792ff`,
  22.451.893 bytes e 34 páginas. A [cópia oficial na pasta 060](https://drive.google.com/file/d/1_UA1-q0N--nGyNKXvxBS-Z_hmjcyeqzF/view)
  corresponde a essa revisão anterior, distinta do PDF atual da raiz.
- [Portal de acesso do IELab](https://ielab.info/resources/gloria).
  As matrizes anuais e os satélites exigem acesso próprio; o catálogo público
  não contém as observações anuais.

Na revisão atual, a página 19 corrige a descrição dos agregados residuais:
a Groenlândia passa a constar em XEU, em vez de XAM. Essa correção documental
não demonstra realocação dos dados anuais; o adaptador preserva as coordenadas
nativas, sem alterar fluxos, códigos regionais ou classificação produtiva.
A licença CC BY-NC 3.0 AU, as unidades, os trechos metodológicos e a cobertura
declarada permanecem iguais. O item ii indica 1990–2028, enquanto o resumo
menciona projeções 2024–2029; essa diferença já existia no PDF anterior e não
autoriza criar observações ausentes.

O contrato registra a referência atual e o histórico em `provenance_history`.
A comparação autenticada fica em
`temp/gloria-060-implementation/results/gloria-release-notes-comparison.json`,
com os hashes, páginas, comparação normalizada e diferenças documentais.

O contrato de unidades está em `config/contracts/gloria060-units.json`.
Valores monetários são multiplicados por 1.000 uma única vez, na importação.
O painel usa USD correntes; não há deflacionamento implícito nem conversão para
paridade de poder de compra. Anos a partir de 2024 são projeções segundo as notas
da versão e precisam ser identificados como tal, caso sejam executados.

## Hipóteses do cálculo

| Componente | Regra operacional | Natureza |
| --- | --- | --- |
| Sistema | Uso: produtos nas linhas e indústrias nas colunas; oferta no bloco inverso | Estrutura verificada no ReadMe |
| Conversão | Identificar indústria/produto correspondente somente após conferir oferta diagonal | Condição testada nos dados anuais |
| Produção | Oferta diagonal; preservação de demanda final e fluxos com seus sinais | Fonte |
| Preços | Camada 001, preços básicos, milhares de USD convertidos em USD | Fonte e conversão de unidade |
| Emprego | Soma Female + Male; qualificação alta/média/baixa apenas como auditoria alternativa | Fonte modelada, sem duplicação |
| Jornada principal | Interpretar o vetor de emprego como proxy de FTE; 40 horas × 52 semanas = 2.080 horas/ano | Hipótese explícita, não horas observadas |
| Empregados | Participação estimada por fontes ILO e hierarquia documentada; horas proporcionais à participação | Modelagem; não identificação nativa do GLORIA |
| Renda laboral total | Remuneração D.1 + 0,5 × renda mista líquida B.3n | Hipótese de repartição da renda mista |
| Depreciação principal | `D=0`; preservar o CFC nativo K.1 com seu sinal original como fluxo separado | Hipótese explícita; depreciação incorporada não incluída |
| Fronteira produtiva | Herdar as decisões WIOD16 por concordância ISIC, com decisão explícita nos agregados mistos | Hipótese classificatória |
| Estoque de capital | Não identificado por CFC ou variação de estoques | Indisponível no cálculo principal |

O catálogo usa `ppl`, mas as notas descrevem emprego estimado por remuneração
dividida por salário anual e mencionam FTE. O sistema conserva o vetor original e
registra essa ambiguidade. Não se apresenta esse vetor como contagem observada
de ocupados. Transferir horas médias por pessoa de outra fonte constitui um
cenário alternativo `headcount_proxy`, com uma hipótese de população adicional.

A política laboral parametriza jornadas alternativas e a parcela laboral da
renda mista (sensibilidades 0 e 1). As fontes, imputações e parâmetros ficam
registrados por coordenada e autenticados no complemento laboral. Ausência não
se torna zero. Totais monetários assinados são preservados; razões que requerem
denominadores positivos ficam indisponíveis quando essa condição falha.

A presença de insumos laborais em todas as coordenadas não implica cobertura
econômica integral de uma taxa. Renda modelada negativa, reprodução não positiva
ou inconsistência entre população, horas e renda podem tornar uma coordenada
inadequada para determinada razão. O agregado mundial permanece indisponível
quando exige cobertura integral não alcançada; não se excluem países
silenciosamente para produzir uma taxa parcial. Os estados e as contagens estão
em `income_coverage.csv`, nos totais anuais e nas notas do painel. Essa limitação
é distinta da disponibilidade dos coeficientes de valor-trabalho e dos fluxos
comerciais.

Há 111 setores produtivos na fronteira estrita e 113 na ampla. Os agregados
mistos 114 (serviços profissionais) e 120 (outros serviços) entram apenas na
ampla. A concordância oficial é por seção: refinamentos de transporte e serviços
de informação são hipóteses explicadas em cada linha de
`config/concordances/gloria060-productive.csv`, não correspondências detalhadas
atribuídas ao fornecedor.

Com colunas normalizadas pela produção, o solver resolve
`lambda = l + lambda (A + D)` no bloco produtivo, com `l = horas / produção`.
No cenário principal, `D=0`. Os demais setores recebem coeficiente de
valor-trabalho zero, mantendo seus fluxos e variáveis da fonte. A cesta familiar
usa a demanda final das famílias do país consumidor;
as taxas nacionais são razões de somas, nunca médias simples das taxas setoriais.

## Aceitação numérica do sistema original

O recibo e `numerical-certificate.json` distinguem os métodos `native_original`
e `output_scaled_original_posteriori`. No primeiro, os gates e o certificado
nativos foram aprovados para o sistema original. No segundo, a rejeição do gate
original permanece registrada: a execução obtém um candidato por mudança de
variável `q=xλ`, com `B=diag(1/x)Z` no cenário `D=0`, e exige um certificado
independente protegido sobre os números originais armazenados em `A` e `l`.
A política do solver do projeto permanece inalterada.

A aprovação nativa da representação escalada é uma flag separada. Quando essa
representação também falha em seu gate e o candidato vem de LU, suas flags
nativas permanecem falsas. Em ambos os casos, a aceitação alternativa exige
limite de erro na norma infinita relativo à solução exata do sistema original
de no máximo `1e-8`. O limite relativo ao `λ` candidato, por componente, é
informado separadamente;
o orçamento normwise não aprova automaticamente componentes pequenas ou nulas.

Antes da certificação alternativa, colunas de `A` compostas integralmente por
zeros exatos recebem a solução analítica `λ_j=l_j`. A regra decorre da própria
equação original: não depende do sinal ou da magnitude do candidato numérico e
não usa tolerância para substituir valores negativos. Coordenadas alteradas,
valores anteriores, valores reconstruídos e trabalho direto ficam no certificado.
O vetor inteiro é então recertificado no sistema original e seu fingerprint é
recalculado. Valores negativos nas demais colunas continuam impedindo a aceitação.
Em 1992, essa identidade resolve o resíduo numérico de aproximadamente
`−1,49e-9 h/USD` em ERI, setor 74, cuja coluna e trabalho direto são exatamente
zero. A prova anual independente dessa reconstrução obteve limite normwise de
aproximadamente `2,40e-9`, abaixo do orçamento `1e-8`, em
`temp/gloria-060-implementation/results/negative-candidate-1992-structural-02/diagnostic.json`.

A prova refere-se exatamente aos coeficientes e ao trabalho direto armazenados
em ponto flutuante, sob as hipóteses aritméticas declaradas. Não certifica a
incerteza econômica, as hipóteses de jornada, os dados projetados ou o erro
anterior de formação dos coeficientes. A derivação e a distinção entre normas
estão na [nota de representações numéricas](eora-numerical-representations-pt.md).

O experimento autenticado de 1990 em
`temp/gloria-060-implementation/results/output-scaling-1990-02/experiment.json`
preservou a rejeição original (`rcond≈5,9984e-8`, mínimo `3,5245e-4`); a
representação escalada passou (`rcond≈4,9650e-4`) e a prova original forneceu
limite relativo à solução exata de aproximadamente `2,2407e-10`. Essa evidência
de resolução não substitui o recibo anual completo nem a validação dos demais
anos e do painel.

O exportador do painel autentica o certificado, confronta suas flags com o recibo
e os totais, recalcula o fingerprint do vetor `λ` original persistido e confere
esse vetor com os coeficientes publicados em `nodes.csv`. As notas do método e
as observações GLORIA mantêm a reprovação original explícita nos anos em escala.

Os CSV numéricos são lidos primeiro como texto UTF-8. O helper aprovado converte
os lexemas decimais originais para binary64 pelo parser `jsonlite`, após validar
sua sintaxe; a inferência de tipos não determina os valores numéricos. O mesmo
helper é usado no runner e no exportador do painel. A escrita usa 17 algarismos
significativos e confere a releitura numérica exata e os textos UTF-8. Vetores de
solução e partições comerciais usam RDS com hash e releitura idêntica.
O fingerprint vetorial legado conserva a impressão decimal do R. A auditoria
independente reconstrói esse payload a partir dos lexemas do CSV autenticado e
confere cada operando em bits com o vetor numérico auditado. Não presume que R
e Python imprimam a mesma cadeia decimal para um mesmo binary64. Essa distinção
foi demonstrada em 2011: RDS, CSV e leitores independentes continham os mesmos
19.680 valores, mas a reimpressão Python de uma coordenada diferia. A correção
preservou os cálculos e os comprovantes; a ponte entre as duas versões exatas do
auditor fica registrada por ano, sem alterar as provas numéricas anteriores.
O detalhe nativo inclui a grade doméstica zerada. O exportador do painel verifica
que seus quatro fluxos são exatamente zero antes de excluir essas linhas da
partição internacional; qualquer valor não zero ou ausente interrompe a
exportação. A transformação anual registra as contagens, preserva os valores
internacionais e mantém o arquivo nativo autenticado na origem.

## Contabilidade e limites verificáveis

As seis contas nativas são D.1, D.29, D.39, B.2n, B.3n e K.1; excedente e renda
mista são líquidos. CFC não deve ser subtraído duas vezes. A identidade de custos
das notas inclui impostos líquidos sobre produtos, que não integram essas seis
contas. Portanto, o manifesto explicita `unverified_without_product_taxes`
quando só a camada básica está disponível. A auditoria de vendas e oferta é
obrigatória, mas não certifica fechamento de custos: o resultado contém
`cost_identity_verified: false` e o resíduo em `accounting.csv`.

As notas da versão também informam tratamento de variações negativas de estoques
por contrapartidas positivas em CFC. Portanto, preserva-se o K.1 publicado, com
essa limitação; ele não constitui uma medição independente de depreciação física.
Dividir CFC por uma taxa arbitrária para fabricar estoque de capital não integra
o cenário principal nem é necessário para valores-trabalho e transferências.

A importação econômica integral encontrou CFC negativo em 2.435 coordenadas de
1990 e 394 de 2010, com magnitudes materiais que não são explicadas pelo
arredondamento monetário. Esses valores assinados permanecem nos dados. O
cenário principal adotado é `depreciation=zero`: não retifica o CFC para zero,
mas define `D=0` na equação de valores-trabalho. Reprodução HFCE, transferências
e taxas de mais-valor resultantes são identificadas como cálculos sem
depreciação incorporada. Estoque de capital e taxa de lucro continuam ausentes.

A extensão `gfcf_positive_cfc` permanece pendente para a série real: o seu
contrato exige CFC não negativo e um perfil fornecedor positivo da FBCF de cada
país usuário, aplicado antes do recorte produtivo. Os testes sintéticos desse
cenário continuam válidos quando essas condições são satisfeitas. Não se
transformam os CFC negativos publicados em positivos nem se constrói um
estoque ou uma composição de capital para habilitar a extensão.

As duas revisões das notas não estipulam um quantum ou número de algarismos
significativos para T/Y/V. A amostra econômica oficial de 2010 apresenta valores
com até cinco algarismos numericamente significativos; por exemplo, `202600`,
`589.64` e `5.477e-06`. O primeiro nó tem resíduo de vendas de aproximadamente
−4,949865 mil USD nos números publicados. Esse resíduo supera o erro numérico
do computador e impede certificar a igualdade exata dos pontos publicados.
A precisão de TQ é distinta e não fundamenta uma tolerância monetária única.
As amostras e seus limites ficam em
`temp/gloria-060-implementation/results/source-audit-2010/tax-prefix-inspection.json`.

Quando explicitamente selecionada, a política `source_rounding` declara a
**hipótese** de arredondamento a cinco algarismos significativos, com
`assumption: true` e `zero_policy: exact_published_zero`. Ela não é atribuída
às notas do fornecedor. Para cada valor não nulo publicado `v`, o raio em
unidades da fonte é `0,5 × 10^(floor(log10(abs(v))) − 4)`. Potências de dez
recebem o raio conservador do lado de maior magnitude; zeros publicados são
considerados exatos nessa hipótese. Os raios são somados por célula nas equações
de vendas e custos, incluindo a oferta, em vez de escolher uma tolerância global
para ajustar um resíduo. Eles nunca modificam Z, Y, produção ou valor adicionado.

A execução confere o texto original de **todas** as células de T, Y e V contra a
grade decimal declarada, durante a única leitura das tabelas. Uma célula com
precisão distinta interrompe a execução e gera `source_precision_failure.json`.
Contagens integrais por tabela e violações ficam em
`accounting.source_rounding_validation`. A conformidade com a grade sustenta a
hipótese de precisão impressa, mas não demonstra que o fornecedor tenha aplicado
esse método de arredondamento nem elimina incerteza econômica ou de estimação.

`source_quantum: 0` permanece no manifesto e não acrescenta tolerância uniforme.
A política de algarismos significativos e um quantum uniforme não nulo são
mutuamente exclusivos. Nenhum parâmetro é ampliado para fazer uma identidade
passar. O limite separado de erro em ponto flutuante usa `γ_k = k·u/(1−k·u)`,
com `u = 2^-53`, contagens de operações de cada redução e normas absolutas que
cobrem cancelamentos. As somas da demanda final usam os valores originais antes
da conversão para USD. `accounting.csv` separa os limites da fonte e da aritmética
do computador; `balancing_applied: false` é preservado. Resíduos fora desses
intervalos, oferta não diagonal, estrutura inesperada, fonte alterada e ausências
indispensáveis interrompem a execução com diagnóstico. As tolerâncias do solver
nativo permanecem as do projeto.

## Execução reproduzível

Use uma campanha gerenciada e configure `WLV_CAMPAIGN_ROOT`, `TEMP`, `TMP` e
`TMPDIR`; os três últimos devem apontar para seu `scratch/`. Nunca execute na
campanha preservada `054`. Caminhos relativos abaixo são relativos à raiz do
repositório; nos planos, use caminhos absolutos ou relativos ao próprio plano.

1. Obtenha pelo acesso autorizado os CSV ou ZIP anuais T, Y, V e TQ, além do
   ReadMe. Não rebatize outra versão como 060.
2. Execute `scripts/prepare_gloria_sources.py --source DIR --readme FILE
   --year YEAR --source-quantum 0 --source-significant-digits 5 --output DIR`
   para registrar a hipótese de precisão impressa descrita acima. Sem
   `--source-significant-digits`, zero exige igualdade dentro do erro numérico.
   Pode repetir `--source`
   para separar os arquivos econômicos dos satélites. O comando exige uma única
   correspondência por tabela, ano, versão e camada; não escolhe duplicatas.
3. Prepare um plano JSON com `annual: [{"year": YEAR, "manifest": FILE}]`,
   `readme_path` e `readme_sha256`. Nenhum ano ausente é criado.
4. Execute `scripts/run_gloria_series.py --plan FILE --output DIR --rscript EXE`.
   A sequência importa, constrói hipóteses de trabalho, prepara o complemento
   laboral e chama `scripts/run_gloria_year.R`. Etapas completas só são retomadas
   após conferência dos hashes. Tentativas incompletas são preservadas para
   diagnóstico; a retomada usa outra pasta da mesma campanha.
5. Execute `scripts/export_gloria_panel.R --plan PANEL_PLAN --output DIR`, usando
   o `panel-plan.json` produzido pela série. A exportação autentica recibos anuais
   e a proveniência da fonte.
6. No repositório `wlvpanel`, importe com `scripts/import-gloria-results.R
   --bundle DIR --install` numa campanha própria. Sem `--install`, o comando
   prepara uma geração de teste. Confira a geração ativa, a seleção GLORIA060, os anos e os
   números exibidos no painel antes de declarar a entrega concluída.

O cálculo anual também pode ser executado isoladamente com
`scripts/run_gloria_year.R --input DIR --output DIR --labour FILE`, incluindo
`--mask productive_broad` para a fronteira alternativa. O principal usa
`--mask productive_strict --depreciation zero`; a política de depreciação deve
ser explicitada também no plano da série. O cenário `gfcf_positive_cfc` permanece
alternativo, sujeito às condições acima. Os resultados contêm dados por setor,
país, fluxos bilaterais, cestas, cobertura de renda, diagnóstico e recibo com
hashes da fonte, complemento, código e saídas.

## Validação

### Série real concluída em 7 de outubro de 2026

A campanha `gloria-060-implementation` executou os 40 anos de 1990 a 2029 com
as fontes oficiais disponibilizadas pelo IELab, preservando as 164 regiões e os
120 setores. O cenário entregue usa a fronteira produtiva estrita, jornada
assumida de 2.080 horas, participação laboral de 0,5 na renda mista e `D=0`.
Os anos 1990–2023 são históricos modelados; 2024–2029 são projeções da fonte.
A autenticação registra CRC e SHA-256 dos membros anuais efetivamente
extraídos. Em 2010, também estão preservados os hashes dos ZIP completos;
não se atribui essa verificação integral de arquivo ZIP aos demais anos.

O conjunto autoritativo é `results/real-series/calculations/zero-structural/`
dentro da campanha. A auditoria independente aprovou os 40 anos, sem novo solve
e sem alteração dos resultados. O maior limite relativo na norma infinita para
a solução do sistema original foi aproximadamente `5,069e-9`, em 2017, abaixo
do orçamento `1e-8`. Todos os anos foram aceitos por
`output_scaled_original_posteriori`; somente 1990 também passou o gate nativo
da representação escalada. As reprovações nativas originais continuam explícitas.

A prova consolidada está em
`temp/gloria-060-implementation/results/independent-series-audit/zero-structural/coverage.json`,
SHA-256 `934b2fe1729adfab73a11f77e67b04d7bd77a4a44f5954e11aa545d2f5bb26ec`.
Ela mantém a versão efetiva do auditor em cada ano: 21 provas da primeira
versão e 19 da sucessora, com a ponte de representação autenticada descrita
acima. As provas anteriores não foram reescritas como se tivessem sido geradas
pela versão seguinte.

Nos 40 anos, o CFC da fonte permanece assinado e o CFC incorporado ao cálculo
é zero. Estoque de capital e taxa de lucro continuam indisponíveis. As duas
taxas mundiais de mais-valor permanecem indisponíveis por falta de cobertura
econômica integral; a existência dos coeficientes e dos resultados comerciais
não remove essa limitação. A identidade de custos não foi certificada.
Esses estados fazem parte da entrega e não representam falha de execução.

### Instalação e verificação do painel

O método `GLORIA060` foi instalado no WLVPanel local na geração
`panel-21ff971d30273e5eb27d`, preservando os 16 métodos anteriores. O manifesto
da geração tem SHA-256
`65c823767c125e75aeec9293731237c00e5b40d303e1cdb3fe82310b925017c5`.
Os consumidores do painel conferiram os valores e as ausências contra o pacote
real, além das unidades, traduções, hipóteses anuais e status temporal dos 40 anos.
O servidor operacional foi deixado disponível em `http://127.0.0.1:3840/`, com
GLORIA selecionado e resultados reais visíveis. O estado e os comprovantes estão
em `temp/gloria-060-implementation/results/delivery-status.json` e na campanha
`D:/Trabalho/Code/wlvpanel/temp/gloria-060-integration/results/`.

A conferência visual e de downloads corrigiu dois problemas de apresentação e
exportação: a escala excessivamente estreita de uma série de jornada constante
e um cabeçalho ausente na sexta coluna de metadados temporais do Excel comercial.
O ajuste do eixo preserva todos os valores; o reparo do cabeçalho preserva o XML
numérico e as verificações de textos, ausências, cobertura e sinais. Os downloads
CSV e XLSX foram obtidos da aplicação operacional e conferidos.

O snapshot do código usado para preparar a geração permanece autenticado e
inalterado. As versões posteriores de `modules/indicators/main.R` e
`utils/trade_workbooks.R`, carregadas pelo servidor, são registradas separadamente
com hashes e diffs literais nas provas em `results/visual-final-01/` da campanha
do painel. Essa distinção preserva o histórico de preparação e identifica o
código efetivamente usado na apresentação e nos downloads, sem reescrever os
resultados calculados.

### Inspeções de fonte e testes auxiliares

A inspeção dos satélites oficiais de 2010 confirmou TQ com 6.130 × 39.360 células
e YQ com 6.130 × 984, além dos CRCs completos dos dois membros do ZIP e da leitura
das contas de emprego. O ZIP tem SHA-256
`69671b4781a53307d81398bb5a0f3eaf0e000f4f9800472704a1ffa0ccd570e1`.
A evidência está em
`temp/gloria-060-implementation/results/source-audit-2010/satellite-inspection.json`
e `employment-partitions-source.csv` na mesma pasta.

Female + Male totaliza 3.182.647.038,9999995 unidades modeladas; as três contas de
qualificação totalizam 3.184.582.100,0476794. A diferença é 1.935.061,04768, cerca
de 0,0608004% do total por sexo. Isso não demonstra que as partições sejam
intercambiáveis. O cenário principal mantém Female + Male e apenas audita a
partição por qualificação; não soma as cinco contas nem renomeia as unidades
como pessoas observadas. Essa inspeção parcial não certifica as matrizes
econômicas, um cálculo completo de 2010 ou sua disponibilização no painel.

Testes Python cobrem importação, classificação, hipóteses laborais, autenticação
e retomada; `tests/testthat/test-gloria-year.R` exercita o solver nativo.
`tests/manual/check-gloria-pipeline.py` executa a cadeia numa fixture pequena e
confere a solução independentemente com NumPy, com e sem depreciação. Seu recibo
declara `actual_gloria_execution: false`. Essa prova não substitui a execução e a
inspeção dos resultados reais no painel.
