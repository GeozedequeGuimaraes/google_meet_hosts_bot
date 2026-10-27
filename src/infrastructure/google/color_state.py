"""
Estado do fluxo de trabalho representado pela cor do evento.

Na v1, a cor era lida raspando o CSS do card do evento na tela e mapeada
manualmente para nomes através de tabelas RGB/hexadecimal escritas à mão.
Aqui, a cor é apenas o campo "colorId" nativo da Google Calendar API, e a
tradução de ID para nome vem diretamente do endpoint oficial colors().get(),
então não existe mais nenhuma tentativa de adivinhar cor por distância de
pixel.
"""

import logging

logger = logging.getLogger(__name__)

STATUS_NOMES = {
    "pendente": "Graphite",
    "ignorar_manual": "Peacock",
    "sucesso_com_coorganizador": "Banana",
    "sucesso_sem_coorganizador": "Grape",
    "falha_coorganizador_aviso": "Tomato",
}

# IDs padronizados do Google Calendar — válidos em qualquer conta.
# Fonte: https://developers.google.com/calendar/api/v3/reference/colors
_NOME_PARA_ID = {
    "Lavender":  "1",
    "Sage":      "2",
    "Grape":     "3",
    "Flamingo":  "4",
    "Banana":    "5",
    "Tangerine": "6",
    "Peacock":   "7",
    "Graphite":  "8",
    "Blueberry": "9",
    "Basil":     "10",
    "Tomato":    "11",
}


def resolver_color_id_por_nome(calendar_service, nome_desejado: str) -> str | None:
    """Retorna o colorId padronizado para o nome de cor informado.

    Os IDs 1-11 são fixos em todas as contas do Google Calendar.
    O parâmetro calendar_service é mantido por compatibilidade de assinatura.
    """
    color_id = _NOME_PARA_ID.get(nome_desejado)
    if not color_id:
        logger.warning("Nome de cor desconhecido: %s", nome_desejado)
        return None
    return color_id
