# Testes e validação

Esta pasta faz parte do código do projeto e deve permanecer no Git:

- `testthat/`: testes automatizados de contratos, cálculo e publicação.
- `smoke/`: verificação de inicialização sem efeitos colaterais.
- `fixtures/`: entradas pequenas e resultados esperados de referência.
- `manual/`: ferramentas reutilizáveis para validações e campanhas explícitas.
- `manual/archive/`: fontes históricas autenticadas, preservadas para consulta.

A CI executa os testes automatizados em Windows e Ubuntu. Saídas, logs, downloads
e diretórios temporários de qualquer execução ficam em `temp/<id>/`, ignorado
pelo Git; não devem ser gravados aqui. Prepare a campanha e as variáveis de
ambiente conforme [a política de campanhas](../docs/local-campaigns.md).

Com a biblioteca restaurada e os temporários direcionados para a campanha:

```sh
Rscript --vanilla tests/smoke/startup.R
Rscript --vanilla -e 'source("renv/activate.R"); testthat::test_dir("tests/testthat", stop_on_failure = TRUE, stop_on_warning = TRUE)'
```

## Integração GLORIA 060

`test_gloria_export.py`, `test_gloria_classification.py`,
`test_gloria_labour.py` e `test_gloria_labour_assumptions.py` verificam os
contratos da fonte, a fronteira produtiva e as hipóteses laborais.
`test_gloria_sources.py` rejeita arquivos ausentes ou ambíguos;
`test_gloria_series.py` verifica retomada autenticada e preservação de tentativas.
`testthat/test-gloria-year.R` executa o solver nativo com dados pequenos.

`manual/check-gloria-pipeline.py` verifica a cadeia completa até o cálculo R e
compara a solução com NumPy, com depreciação zero e CFC distribuído pela FBCF.
Essa prova declara `actual_gloria_execution: false`. Uma execução real exige
arquivos anuais oficiais e verificação dos resultados no WLVPanel. Os testes do
importador ficam no repositório do painel; fixtures não são instaladas como
resultados reais. Use uma campanha ativa e direcione `TEMP`, `TMP` e `TMPDIR`
ao seu `scratch/` antes de executar os testes.

`manual/audit-gloria-annual.py` confere os resultados reais contra os insumos,
as equações originais, o certificado numérico e os hashes do recibo. A série
1990–2029 foi auditada integralmente na campanha
`temp/gloria-060-implementation/results/independent-series-audit/zero-structural/`.
`coverage.json` relaciona as 40 provas e suas versões efetivas;
`delivery-summary.json`, produzido por `manual/summarize-gloria-delivery.py`,
consolida cobertura, limites, hipóteses e proveniência sem repetir o solve.
