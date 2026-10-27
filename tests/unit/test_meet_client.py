from unittest.mock import MagicMock
from src.infrastructure.google.meet_gateway import (
    extrair_codigos_meet,
    resolver_nome_do_space_com_servico,
    adicionar_coorganizador,
)


class _FakeExecute:
    def __init__(self, payload):
        self.payload = payload

    def execute(self):
        return self.payload


class _FakeSpaces:
    def __init__(self, payload):
        self.payload = payload
        self.requested_names = []

    def get(self, name):
        self.requested_names.append(name)
        return _FakeExecute(self.payload)


class _FakeMeetService:
    def __init__(self, payload):
        self._spaces = _FakeSpaces(payload)

    def spaces(self):
        return self._spaces


def test_extracts_meet_codes_from_conference_data_and_url():
    event = {
        "conferenceData": {
            "conferenceId": "abc-defg-hij",
            "entryPoints": [{"entryPointType": "video", "uri": "https://meet.google.com/xyz-wxyz-abc"}],
        }
    }

    assert extrair_codigos_meet(event) == ["abc-defg-hij", "xyz-wxyz-abc"]


def test_resolves_canonical_space_name_with_service():
    event = {"conferenceData": {"conferenceId": "abc-defg-hij"}}
    service = _FakeMeetService({"name": "spaces/canonical-space"})

    assert resolver_nome_do_space_com_servico(service, event) == "spaces/canonical-space"
    assert service._spaces.requested_names == ["spaces/abc-defg-hij"]


def test_resolves_candidate_without_service_for_unit_paths():
    event = {"conferenceData": {"conferenceId": "abc-defg-hij"}}

    assert resolver_nome_do_space_com_servico(None, event) == "spaces/abc-defg-hij"


def test_adicionar_coorganizador_envia_body_correto():
    """Garante que o body segue o schema Member da Meet API v2: user.email, não email raiz."""
    svc = MagicMock()
    svc.spaces().members().create().execute.return_value = {}

    sucesso, _ = adicionar_coorganizador(svc, "spaces/abc", "fulano@ufpe.br")

    assert sucesso is True
    call_kwargs = svc.spaces().members().create.call_args
    body = call_kwargs.kwargs.get("body") or call_kwargs.args[0] if call_kwargs.args else call_kwargs.kwargs["body"]
    assert body["email"] == "fulano@ufpe.br", "email deve estar na raiz do body"
    assert body["role"] == "COHOST"
    assert "user" not in body, "Meet API v2 não usa campo 'user' no Member"
