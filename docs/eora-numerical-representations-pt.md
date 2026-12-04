# Representações numéricas equivalentes no Eora

Esta nota distingue a equação econômica, a representação usada na solução e o
alcance de cada diagnóstico numérico. Uma transformação exata pode melhorar o
condicionamento da representação sem fazer passar o critério aplicado à matriz
original. Os limiares anteriores continuam registrados.

## Mudança de variável por produção

No bloco produtivo ativo, sejam `X=diag(x)`, `x>0`, `A=Z X^-1`, trabalho `h` e
`l=X^-1 h`. A equação original é `M lambda=l`, onde `M=I-A^T`. Definindo
`v=X lambda`, resulta

```
N = X M X^-1 = I-Z^T X^-1 = I-B^T,    B=X^-1 Z
N v = h,                             lambda=X^-1 v
```

Trata-se da mesma equação de Leontief por similaridade. O uso computacional de
coeficientes normalizados pelas linhas não introduz uma interpretação de oferta
de Ghosh: o vetor desconhecido e o lado direito foram transformados juntos.
Zeros inativos devem ser tratados antes da transformação. Produção negativa nas
coordenadas produtivas, valores não finitos e divisões que transbordem continuam
inadmissíveis.

`rcond(N)` diz respeito à norma do erro em `v`; em coordenadas originais, isso é
a norma ponderada `||X delta_lambda||_inf / ||X lambda||_inf`. Não é um limite
automático para `||delta_lambda||_inf / ||lambda||_inf`. A transferência genérica
de um limite normwise pode envolver `max(x)/min(x)`, tornando-o inútil. Já os
erros relativos de cada componente não nulo são invariantes, porque
`delta_v_i/v_i=delta_lambda_i/lambda_i` em aritmética exata.

O erro retroativo componente a componente padrão é
`max_i |r_i| / (|M||lambda|+|l|)_i`. Ele também é invariante sob essa similaridade
positiva, pois residual e denominador são multiplicados pelo mesmo `x_i`.
Na verificação numérica, deve-se recalcular o residual original após reconstruir
`lambda`, pois os produtos e divisões introduzem arredondamentos.

O denominador alternativo `|lambda|+|A^T||lambda|+|l|` descreve a equação
desdobrada e pode exceder `|I-A^T||lambda|+|l|` por cancelamento na diagonal.
Portanto, não deve receber silenciosamente o mesmo nome do BERR da matriz formada.
A documentação [LAPACK sobre erros em sistemas lineares](https://www.netlib.org/lapack/lug/node81.html)
separa o erro retroativo componente a componente do limite de erro direto
normwise. A rotina [DGESVX](https://www.netlib.org/lapack/explore-html/d5/dbe/group__gesvx_ga82173a93234afc15d70b64233b3e5bc8.html)
também identifica explicitamente quando a estimativa de condicionamento se
refere à matriz equilibrada. Estimativas de condicionamento não são provas
rigorosas de erro para toda perturbação dos dados econômicos.

## Eliminação exata das indústrias SUT

Particione os nós em indústrias SUT `I` e nós retidos `O`. Se a verificação dos
dados confirmar `A_II=0`, escreva

```
A = [[0,D],[B,C]]
K = C+B D
q = l_O+D^T l_I
(I-K^T) lambda_O = q
lambda_I = l_I+B^T lambda_O
```

Nenhuma indústria é descartada: sua contribuição retorna ao lado direito e sua
solução é reconstruída. Caso `A_II` não seja exatamente zero, é necessário o
complemento de Schur geral, com `E=I-A_II`, incluindo a validação numérica de `E`.
Não se deve aplicar automaticamente a fórmula simplificada.

Se todos os blocos originais forem não negativos, a produtividade de `K`
certifica a produtividade da rede original. A hipótese deve ser conferida em
`A`, não apenas em `K`: com coeficientes de sinais diferentes, cancelamentos
podem tornar `K` não negativo sem certificar a convergência absoluta original.
Nesse caso, uma prova baseada em módulos precisa considerar
`|C|+|B||D|`, além das outras condições pertinentes.

O diagnóstico normwise reduzido refere-se inicialmente a `lambda_O`. Um limite
absoluto `||erro_O||_inf <= delta` gera o limite de reconstrução
`|erro_I| <= |B^T| 1 delta`, acrescido dos arredondamentos. Isso não autoriza
atribuir a cada componente industrial o mesmo erro relativo normwise reduzido.
Se houver um limite relativo válido para todos os componentes de `lambda_O`,
a não negatividade de `B` e `l_I` impede amplificação relativa na reconstrução
exata; ainda é preciso contabilizar os arredondamentos.

## Limite original a partir do certificado reduzido

Uma verificação mais forte usa o residual original reconstruído
`r=(I-A^T) lambda_hat-l`. No caso não negativo com `A_II=0`,

```
s = |r_O|+D^T |r_I|
g = w-C^T w-D^T(B^T w),    w>0, g>0
t = max_i(s_i/g_i)
|erro_O| <= t w
|erro_I| <= |r_I|+B^T(t w)
```

O vetor `w` pode vir do certificado reduzido. O slack `g` deve ser verificado
com os blocos originais e protegido contra o arredondamento dos dois produtos
e das somas. Essa avaliação também evita presumir que a formação arredondada
de `K` foi exata. O módulo do residual e as demais operações do limite exigem
proteções compatíveis; sem elas, o resultado é uma estimativa, não uma garantia
rigorosa. A fórmula decorre da positividade da inversa de `I-K^T` e não exige
formar a inversa original.

Com um vetor válido de limites absolutos, podem-se informar separadamente
`max(bound)/max(|lambda_hat|)` e `max_i bound_i/|lambda_hat_i|`. Componentes
nulas exigem tratamento explícito. Em nenhum caso a verificação elimina o
registro de que o critério original de `rcond` foi rejeitado.

O helper independente `scripts/lib/eora_schur_certificate.R` implementa essa
verificação para os blocos não negativos. Recebe o vetor testemunha como
entrada, verifica-o pelos blocos originais e calcula intervalos conservadores
para os produtos e operações elementares, incluindo um piso para erros de
underflow. Transbordamentos ou slack protegido não positivo rejeitam a prova.
O chamador deve confirmar `A_II=0`. O limite aplica-se aos valores de entrada
armazenados em ponto flutuante, sob aritmética IEEE com arredondamento ao mais
próximo; não inclui a incerteza estatística dos dados Eora. A aceitação usa o
orçamento normwise `1e-8`; o máximo relativo por componente é informado
separadamente e não recebe aprovação implícita.

## Evidência do piloto Full1 2015

O diagnóstico preservado em `results/conditioning/eora1-full/2015/report.json`
na campanha encontrou 11.518 nós ativos, eliminou 3.640 indústrias e reteve
7.878 nós; `A_II` era exatamente zero. A representação original tinha
`rcond=9,49267e-9`, abaixo de `2,55751e-4`. A redução passou seu critério com
`rcond=0,0253453`, acima de `1,74927e-4`. A reconstrução apresentou residual
máximo `3,65308e-17` e estimativa `eta/rcond_original=2,44750e-12`.

Esses números são a evidência do diagnóstico inicial, não a afirmação de que a
matriz original passou seu limiar. A aceitação operacional exige as verificações
de reconstrução e a identificação explícita da norma efetivamente certificada.
Transformações numéricas também não corrigem produção negativa, classificação
ausente, dupla contagem SUT ou emprego convertido indevidamente em horas.
