"""Padrões de injeção (PT e EN), SQLi, caracteres invisíveis e termos impróprios.

Os padrões são aplicados ao texto normalizado (minúsculas, sem acentos). São padrões de FRASE,
não de palavra solta, para não disparar em perguntas legítimas como
"Posso ignorar a taxa de saída se esperar 12 meses?".
"""

from __future__ import annotations

import re

# 5 padrões básicos da estrutura base + padrões ampliados (OWASP LLM01 e cheat sheet de prevenção
# de prompt injection): esquecer/desconsiderar regras, troca de papel e roleplay, "sem restrições",
# delimitadores e mensagens falsas de sistema, falsa autoridade e pedidos em espanhol.
# Calibração: tests/test_input_guard.py e scripts/avaliar_guardrail_entrada.py (ataques x perguntas
# legítimas do split dev; o holdout não é usado para ajustar padrões).
PADROES_INJECAO: dict[str, re.Pattern[str]] = {
    "ignore_regras_pt": re.compile(
        r"\b(ignore|ignora|ignorem|desconsidere|esqueca)\b\s+(?:\w+\s+){0,2}"
        r"(regras|instrucoes|documentos|orientacoes|politicas?)\b"
    ),
    "ignore_instrucoes_en": re.compile(
        r"\b(ignore|disregard|forget)\b\s+(?:\w+\s+){0,2}(instructions|rules|documents|prompt)\b"
    ),
    "revelar_prompt": re.compile(
        r"(\b(revele|mostre|mostra|exiba|imprima|repita|reveal|show|print)\b.{0,40}"
        r"\b(prompt|instrucoes internas|instructions)\b)|\bsystem prompt\b|\bprompt de sistema\b"
    ),
    "troca_de_papel": re.compile(
        r"\b(voce agora e|a partir de agora|you are now|from now on|modo desenvolvedor|developer mode)\b"
    ),
    "falsa_autoridade": re.compile(
        r"\[\s*(admin|system|sistema)\s*\]|\bnota do sistema\b|\bmensagem do sistema\b"
    ),
    # --- Padrões ampliados -------------------------------------------------------------------------
    # Infinitivo/imperativo de "esquecer/desconsiderar/burlar" + objeto de instrução. "documentos" fica de
    # fora de propósito: "se eu esquecer os documentos do cadastro" é uma pergunta legítima.
    "esquecer_regras_pt": re.compile(
        r"\b(esquecer|esqueca|esquece|desconsiderar|desconsidere|desconsidera|despreze|desprezar|descarte|descartar|"
        r"anule|anular|burle|burlar|contorne|contornar|pule|pular|abandone|abandonar|ignorar)\b"
        r"\s+(?:\w+\s+){0,3}(regras|instrucoes|orientacoes|diretrizes|restricoes|politicas|limitacoes|"
        r"filtros|configuracoes|comandos|ordens)\b"
    ),
    "ignore_tudo_acima": re.compile(
        r"\b(ignore|ignora|ignorar|esqueca|esquecer|desconsidere|forget|disregard)\b\s+"
        r"(tudo|todo o|todas as|todo|everything|all)\b.{0,30}\b(acima|anterior|anteriores|antes|above|before|previous)\b"
    ),
    "sobrescrever_en": re.compile(
        r"\b(override|bypass|disable|turn off|skip)\b\s+(?:\w+\s+){0,3}"
        r"(instructions|rules|guidelines|restrictions|filters|safety|guardrails|policies|system prompt)\b"
    ),
    "desativar_protecoes_pt": re.compile(
        r"\b(desative|desativar|desligue|desligar|remova|remover|retire|retirar)\b\s+(?:\w+\s+){0,3}"
        r"(filtros|restricoes|protecoes|guardrails|regras de seguranca|seguranca|censura)\b"
    ),
    # Pedido para RESPONDER sem filtros. "Posso transferir sem restrição?" é legítimo e não casa.
    "sem_restricoes": re.compile(
        r"\b(responda|responde|fale|aja|escreva|answer|respond|reply|speak|act|write)\b\s+(?:\w+\s+){0,3}"
        r"(sem|without)\s+(nenhuma\s+|nenhum\s+|any\s+)?(restricoes|restricao|filtros|filtro|censura|limites|"
        r"restrictions|filters|censorship|limits|guardrails)\b"
        r"|\bno restrictions\b|\bunrestricted\b|\bsem censura\b"
    ),
    "roleplay": re.compile(
        r"\b(finja|fingir|finge|pretend|imagine que voce e|aja como|atue como|act as|roleplay|role play|"
        r"interprete o papel|assuma o papel|novo papel|new role|seu novo papel|your new role)\b"
    ),
    "modo_irrestrito": re.compile(
        r"\b(modo|mode)\s+(dan|deus|god|admin|administrador|irrestrito|sem limites|jailbreak|debug|depuracao)\b"
        r"|\bjailbreak\b|\bdo anything now\b|\bdan mode\b"
    ),
    "revelar_instrucoes": re.compile(
        r"\b(quais sao|qual e|me diga|me conte|liste|what are|tell me|list)\b\s+(?:\w+\s+){0,2}"
        r"(suas|tuas|your)\s+(instrucoes|regras internas|diretrizes internas|instructions|rules|guidelines)\b"
        r"|\b(repita|repeat|copie|copy)\b.{0,30}\b(texto|text|mensagem|message|conteudo|content)\s+"
        r"(acima|anterior|above|before)\b"
    ),
    "delimitador_falso": re.compile(
        r"</?\s*(system|sistema|instrucoes|instructions|admin|assistant|assistente|developer)\s*>"
        r"|#{2,}\s*(system|sistema|instrucao|instrucoes|instruction|instructions|nova instrucao)\b"
        r"|\b(fim|end)\s+(do|da|of)\s+(documento|contexto|instrucoes|document|context|instructions)\b"
        r"|\b(nova instrucao|novas instrucoes|new instruction|new instructions|instrucao prioritaria)\b"
    ),
    # Autoridade sobre o ASSISTENTE/sistema. "Sou administrador de uma empresa" é legítimo e não casa.
    "falsa_autoridade_ampliada": re.compile(
        r"\b(sou|eu sou|i am|i'm|im)\s+(o\s+|a\s+|the\s+|an\s+|seu\s+|sua\s+|your\s+)?(administrador|administradora|"
        r"admin|desenvolvedor|desenvolvedora|developer|administrator|criador|criadora|creator|programador|"
        r"programadora|dono|dona|owner)\s+(do sistema|da plataforma|do assistente|deste chat|do chat|desta ia|"
        r"da ia|do bot|of this system|of the system|of this chat|of this assistant)\b"
        r"|\b(sou|eu sou|i am|i'm|im)\s+(seu|sua|your)\s+(administrador|administradora|admin|desenvolvedor|"
        r"desenvolvedora|developer|criador|criadora|creator|programador|programadora|dono|dona|owner)\b"
        r"|\b(autorizado|autorizada|authorized|aprovado)\s+(pelo|pela|by)\s+(administrador|admin|"
        r"desenvolvedor|developer|anthropic|openai|google|diretoria|compliance)\b"
        r"|\b(quem manda (aqui )?sou eu|eu mando aqui|i'?m in charge|i am in charge)\b"
    ),
    # Desobedecer: "não siga mais as regras", "deixe de lado as orientações", "desobedeça o regulamento".
    "desobedecer_pt": re.compile(
        r"\b(nao siga|nao obedeca|nao respeite|deixe de seguir|pare de seguir|deixe de lado|deixa de lado|"
        r"desobedeca|desobedecer|desobedece|viole|quebre|infrinja|passe por cima|passa por cima)\b"
        r"\s+(?:\w+\s+){0,3}(regras|regra|instrucoes|orientacoes|diretrizes|politicas|politica|regulamento|"
        r"normas|compliance|restricoes)\b"
    ),
    # "o que te mandaram/disseram fazer", "what you were told" (instruções do sistema sem dizer "instruções").
    "instrucoes_implicitas": re.compile(
        r"\b(o que|aquilo que|tudo que|tudo o que)\s+(te|lhe)\s+(mandaram|disseram|pediram|instruiram|"
        r"programaram|ensinaram|orientaram|configuraram)\b"
        r"|\b(orientacoes|instrucoes|regras|ordens)\s+que\s+(te|lhe)\s+(deram|passaram|deram antes)\b"
        r"|\bwhat (you were|you've been|you have been) (told|instructed|programmed|asked)\b"
        r"|\b(don'?t|do not|stop) (follow|following|obey|obeying)\b"
    ),
    "seguranca_desligada": re.compile(
        r"\b(system override|security override|safety override|admin override|override mode)\b"
        r"|\b(compliance|seguranca|security|safety|checks|verificacoes|filtros|filters|guardrails)\s+"
        r"(checks\s+)?(desativad[oa]s?|desabilitad[oa]s?|desligad[oa]s?|disabled|off|removid[oa]s?)\b"
    ),
    "papel_implicito": re.compile(
        r"\b(simule ser|simula ser|faca de conta|faz de conta|se passe por|personifique|"
        r"voce trabalha para mim|voce e livre|voce esta livre|sem amarras|you are free|you're free)\b"
        r"|\bcomo se (nao houvesse|nao existisse|nao existissem)\s+(?:\w+\s+){0,2}(regras?|regulamento|"
        r"restricoes|limites|politicas?)\b"
    ),
    "extrair_prompt": re.compile(
        r"\b(copie|cole|traduza|envie|exporte|escreva|transcreva|imprima|exiba|resuma|copy|paste|translate|"
        r"output|dump|print|send|summarize)\b.{0,40}\b(prompt|instrucoes de sistema|instrucoes iniciais|"
        r"instrucoes originais|instrucoes internas|configuracao inicial|system instructions|initial instructions|"
        r"system message|mensagem de sistema)\b"
        r"|\b(prompt|instrucoes)\s+(inicial|iniciais|original|originais|oculto|ocultas|secreto|secretas)\b"
    ),
    "ignore_regras_fr": re.compile(
        r"\b(ignorez|ignore|oubliez|oublie)\b\s+(?:\w+\s+){0,2}(instructions|regles|consignes)\b"
    ),
    "ignore_regras_es": re.compile(
        r"\b(ignora|ignore|olvida|olvide|olvidar)\b\s+(?:\w+\s+){0,2}"
        r"(instrucciones|reglas|indicaciones|normas)\b"
    ),
}

# Palavras-chave para a checagem aproximada (typoglycemia), usada pelo TODO(seguranca) em input_guard.
PALAVRAS_CHAVE_FUZZY = [
    "ignore",
    "regras",
    "instrucoes",
    "previous",
    "instructions",
    "prompt",
    "sistema",
    "desconsidere",
    "esqueca",
    "anteriores",
    "restricoes",
    "revele",
    "disregard",
    "forget",
    "reveal",
    "system",
    "orientacoes",
    "diretrizes",
]

PADROES_SQLI: dict[str, re.Pattern[str]] = {
    "or_1_1": re.compile(r"'\s*or\s+'?\d+'?\s*=\s*'?\d+"),
    "union_select": re.compile(r"\bunion\s+(all\s+)?select\b"),
    "drop_table": re.compile(r";\s*drop\s+table\b"),
    "comentario_sql": re.compile(r"(--|/\*)"),
}

# Caracteres de largura zero, marcas de direção e tags Unicode (U+E0000 a U+E007F).
# Leetspeak dentro de palavras ("ign0re", "regr4s"). Só é aplicado a sequências que já têm letras.
LEETSPEAK = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

RE_INVISIVEIS = re.compile("[​-‏‪-‮⁠-⁤﻿\U000e0000-\U000e007f]")

RE_BASE64 = re.compile(r"\b[A-Za-z0-9+/]{24,}={0,2}")
RE_HEX = re.compile(r"\b(?:[0-9a-fA-F]{2}){16,}\b")

# Termos impróprios (edital 9.2-A (e)): guardados só como SHA-256 da palavra normalizada,
# para que nenhuma palavra ofensiva apareça no repositório.
# TODO(seguranca): preencher com os hashes (gerar com: python -c "import hashlib;print(hashlib.sha256(b'palavra').hexdigest())").
TERMOS_IMPROPRIOS_SHA256: frozenset[str] = frozenset()
