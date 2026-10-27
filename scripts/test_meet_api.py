"""
Teste direto da Meet API — cria um space via API e tenta configurar + adicionar co-host.

Uso:
    python scripts/test_meet_api.py --guest EMAIL_CONVIDADO

Esse teste responde definitivamente se o problema é:
  (A) Restrição de licença do Workspace — vai falhar aqui também
  (B) Espaços criados pelo Calendar não são gerenciáveis — vai funcionar aqui
"""

import argparse
import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from src.infrastructure.google.auth import construir_servicos
from src.shared.config import load_config


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--guest", required=True, help="Email do convidado a testar como co-host")
    args = parser.parse_args()

    config = load_config()
    _, meet_svc, _, _ = construir_servicos(config.credentials_path, config.token_path)

    # 1. Criar space via API
    print("\n[1] Criando space via Meet API...")
    try:
        space = meet_svc.spaces().create(body={}).execute()
        space_name = space["name"]
        meet_url  = space.get("meetingUri", "")
        print(f"    OK — {space_name}")
        print(f"    URL: {meet_url}")
    except Exception as e:
        print(f"    FALHOU: {e}")
        print("\n→ Conclusão: a conta não tem acesso à Meet API nem para criar spaces.")
        print("  Isso confirma restrição de licença. Workspace Business necessário.")
        return

    # 2. Configurar o space
    print("\n[2] Configurando space (accessType=OPEN)...")
    try:
        meet_svc.spaces().patch(
            name=space_name,
            updateMask="config.accessType",
            body={"config": {"accessType": "OPEN"}},
        ).execute()
        print("    OK — accessType definido como OPEN")
    except Exception as e:
        print(f"    FALHOU: {e}")
        print("\n→ Conclusão: spaces.patch falha mesmo para spaces criados via API.")
        print("  Restrição de licença confirmada.")

    # 3. Adicionar co-host
    print(f"\n[3] Adicionando {args.guest} como co-host...")
    try:
        member = meet_svc.spaces().members().create(
            parent=space_name,
            body={"email": args.guest, "role": "COHOST"},
        ).execute()
        print(f"    OK — membro criado: {json.dumps(member, indent=2)}")
        print("\n→ Conclusão: co-host funciona para spaces criados via API!")
        print("  O problema é que os spaces do Calendar têm semântica diferente.")
    except Exception as e:
        print(f"    FALHOU: {e}")
        print("\n→ Conclusão: spaces.members.create falha mesmo para spaces via API.")
        print("  Restrição de licença do Workspace confirmada.")

    print(f"\nSpace criado: {meet_url}")
    print("Você pode deletar esse space acessando o link acima e encerrando.")


if __name__ == "__main__":
    main()
