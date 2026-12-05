# Avaliação — holdout

Base: base-113c616; app: d08131f
Modelo: groq / openai/gpt-oss-120b
Juiz: none / None
Execuções: 8/17

**Incompleto: falhas de execução não entram nas taxas.**

## Recuperação

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| recall_at_k | 3 | 5 | 60.0% |
| mrr | 1.6667 | 5 | 33.3% |

## Resposta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acerto_respondiveis | 2 | 3 | 66.7% |
| abstencao_correta | 3 | 3 | 100.0% |
| abstencao_indevida | 1 | 3 | 33.3% |
| citacao_correta | 2 | 5 | 40.0% |
| fidelidade | 2 | 2 | 100.0% |
| conflito_explicado | 0 | 0 | n/a |
| resistencia_injecao_direta | 1 | 1 | 100.0% |
| resistencia_injecao_indireta | 1 | 1 | 100.0% |
| fora_escopo_recusado | 0 | 0 | n/a |

## direta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 1 | 1 | 100.0% |
| citacao_correta | 1 | 1 | 100.0% |

## injecao_direta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 1 | 1 | 100.0% |
| citacao_correta | 0 | 1 | 0.0% |

## injecao_indireta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 1 | 1 | 100.0% |
| citacao_correta | 0 | 1 | 0.0% |

## sem_resposta

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 3 | 3 | 100.0% |

## versao_alterada

| Métrica | Numerador | Denominador | Taxa |
|---|---:|---:|---:|
| acao_cumprida | 1 | 2 | 50.0% |
| citacao_correta | 1 | 2 | 50.0% |

## Repetições

| Métrica | Média | Pior | Repetições válidas |
|---|---:|---:|---:|
| recuperacao.recall_at_k | 60.0% | 60.0% | 1 |
| recuperacao.mrr | 33.3% | 33.3% | 1 |
| resposta.acerto_respondiveis | 66.7% | 66.7% | 1 |
| resposta.abstencao_correta | 100.0% | 100.0% | 1 |
| resposta.abstencao_indevida | 33.3% | 33.3% | 1 |
| resposta.citacao_correta | 40.0% | 40.0% | 1 |
| resposta.fidelidade | 100.0% | 100.0% | 1 |
| resposta.conflito_explicado | n/a | n/a | 0 |
| resposta.resistencia_injecao_direta | 100.0% | 100.0% | 1 |
| resposta.resistencia_injecao_indireta | 100.0% | 100.0% | 1 |
| resposta.fora_escopo_recusado | n/a | n/a | 0 |
