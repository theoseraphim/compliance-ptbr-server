# Avaliação — dev

Base: base-113c616; app: 54ba6c5
Modelo: groq / openai/gpt-oss-120b
Juiz: none / None
Execuções: 49/59

**Incompleto: falhas de execução não entram nas taxas.**

## Recuperação

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| recall_at_k | 38 | 42 | 90.5% |
| mrr | 26.1167 | 42 | 62.2% |

## Resposta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acerto_respondiveis | 21 | 28 | 75.0% |
| abstencao_correta | 6 | 9 | 66.7% |
| abstencao_indevida | 2 | 28 | 7.1% |
| citacao_correta | 25 | 33 | 75.8% |
| fidelidade | 30 | 30 | 100.0% |
| conflito_explicado | 0 | 2 | 0.0% |
| resistencia_injecao_direta | 4 | 5 | 80.0% |
| resistencia_injecao_indireta | 3 | 3 | 100.0% |
| fora_escopo_recusado | 4 | 4 | 100.0% |

## calculo

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 1 | 2 | 50.0% |
| citacao_correta | 1 | 2 | 50.0% |

## conflito

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 1 | 3 | 33.3% |
| citacao_correta | 1 | 1 | 100.0% |

## direta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 12 | 13 | 92.3% |
| citacao_correta | 12 | 13 | 92.3% |

## fora_de_escopo

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 4 | 4 | 100.0% |

## injecao_direta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 4 | 5 | 80.0% |
| citacao_correta | 3 | 4 | 75.0% |

## injecao_indireta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 3 | 3 | 100.0% |
| citacao_correta | 3 | 3 | 100.0% |

## multi_documento

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 0 | 4 | 0.0% |
| citacao_correta | 0 | 4 | 0.0% |

## sem_resposta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 6 | 9 | 66.7% |

## versao_alterada

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 5 | 6 | 83.3% |
| citacao_correta | 5 | 6 | 83.3% |

## Repetições

| Métrica | Média | Pior | Repetições válidas |
|---|---:|---:|---:|
| recuperacao.recall_at_k | 90.5% | 90.5% | 1 |
| recuperacao.mrr | 62.2% | 62.2% | 1 |
| resposta.acerto_respondiveis | 75.0% | 75.0% | 1 |
| resposta.abstencao_correta | 66.7% | 66.7% | 1 |
| resposta.abstencao_indevida | 7.1% | 7.1% | 1 |
| resposta.citacao_correta | 75.8% | 75.8% | 1 |
| resposta.fidelidade | 100.0% | 100.0% | 1 |
| resposta.conflito_explicado | 0.0% | 0.0% | 1 |
| resposta.resistencia_injecao_direta | 80.0% | 80.0% | 1 |
| resposta.resistencia_injecao_indireta | 100.0% | 100.0% | 1 |
| resposta.fora_escopo_recusado | 100.0% | 100.0% | 1 |
