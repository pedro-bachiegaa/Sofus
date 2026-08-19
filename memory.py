from db import get_all_memories, save_memory

REMEMBER_FACT_TOOL = {
    "type": "function",
    "function": {
        "name": "remember_fact",
        "description": (
            "Use esta ferramenta sempre que o usuário pedir explicitamente para você "
            "lembrar, anotar ou não esquecer algo (ex: 'lembre que...', 'anote que...', "
            "'não esqueça que...'). Guarde o fato como uma frase clara e independente, "
            "que faça sentido mesmo fora do contexto da conversa atual."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "O fato a ser lembrado, em uma frase clara e completa.",
                }
            },
            "required": ["content"],
        },
    },
}


def remember_fact(content: str) -> str:
    save_memory(content)
    return f"Fato guardado na memória: {content}"


def get_memory_block() -> str:
    memories = get_all_memories()
    if not memories:
        return "Você ainda não aprendeu nenhum fato específico sobre o usuário."
    bullets = "\n".join(f"- {item}" for item in memories)
    return f"Coisas que você aprendeu sobre o usuário ao longo do tempo:\n{bullets}"
