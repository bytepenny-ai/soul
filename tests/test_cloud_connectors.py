"""Cloud connector mechanics: AWS SigV4 (checked against AWS's get-vanilla example), XML answers, Azure's
client-credentials sign-in, and a login kept in the address but out of logs. No real calls."""

import logging
from datetime import UTC, datetime

import httpx

from app.connectors.aws_signer import AwsSigner
from app.connectors.catalog import ConnectorCatalog
from app.connectors.http_action import HttpAction
from app.connectors.session_tokens import SESSION_TOKENS
from app.connectors.xml_reader import XmlReader
from app.log_redact import SecretUrlFilter

EC2_XML = """<?xml version="1.0" encoding="UTF-8"?>
<DescribeInstancesResponse xmlns="http://ec2.amazonaws.com/doc/2016-11-15/">
  <requestId>r-1</requestId>
  <reservationSet>
    <item><reservationId>r-0a</reservationId><instancesSet>
      <item><instanceId>i-0abc1234def</instanceId><instanceState><name>running</name></instanceState></item>
      <item><instanceId>i-0abc1234dee</instanceId><instanceState><name>stopped</name></instanceState></item>
    </instancesSet></item>
  </reservationSet>
</DescribeInstancesResponse>"""


def test_aws_signature_matches_the_published_example():
    request = httpx.Request("GET", "https://example.amazonaws.com/")
    signer = AwsSigner("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
    signer.sign(request, now=datetime(2015, 8, 30, 12, 36, tzinfo=UTC), scope=("service", "us-east-1"))
    assert request.headers["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        "SignedHeaders=host;x-amz-date, Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"
    )


def test_xml_reads_like_json():
    body = XmlReader.read(EC2_XML)
    [reservation] = body["reservationSet"]
    assert [i["instanceState"]["name"] for i in reservation["instancesSet"]] == ["running", "stopped"]
    assert XmlReader.read("<R><volumeSet/><note>hi</note></R>") == {"volumeSet": [], "note": "hi"}


def _action(connector: str, name: str, handler) -> HttpAction:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    manifest = ConnectorCatalog(client).load().manifests[connector]
    return HttpAction(manifest, name, manifest.actions[name], client)


async def test_aws_lists_ec2_servers_signed_for_the_region():
    seen: list[httpx.Request] = []

    def ec2(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=EC2_XML)

    secret = {"access_key_id": "AKIDEXAMPLE", "secret_access_key": "s", "region": "eu-central-1"}
    response = await _action("aws", "list_instances", ec2)._send({}, secret)
    assert seen[0].url.host == "ec2.eu-central-1.amazonaws.com"
    assert "/eu-central-1/ec2/aws4_request" in seen[0].headers["Authorization"]
    assert "Action=DescribeInstances" in str(seen[0].url)
    assert response.status_code == 200


async def test_azure_signs_in_with_client_credentials_then_reads_the_subscription():
    seen: list[httpx.Request] = []

    def azure(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "az-token", "expires_in": 3599})
        return httpx.Response(200, json={"value": [{"name": "vm-1"}]})

    secret = {"client_id": "cid", "client_secret": "cs", "tenant_id": "tenant-1", "subscription_id": "sub-1"}
    action = _action("azure", "list_vms", azure)
    SESSION_TOKENS.forget(action.manifest, secret)
    await action._send({}, secret)
    login, call = seen
    assert login.url.path == "/tenant-1/oauth2/v2.0/token" and b"client_credentials" in login.content
    assert call.url.path == "/subscriptions/sub-1/providers/Microsoft.Compute/virtualMachines"
    assert call.headers["Authorization"] == "Bearer az-token"


async def test_trello_sends_its_key_and_token_in_the_query():
    seen: list[httpx.Request] = []

    def trello(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[])

    action = _action("trello", "list_boards", trello)
    await action._send(action._checked({}), {"token": "tok", "key": "k1"})
    assert seen[0].url.params["key"] == "k1" and seen[0].url.params["token"] == "tok"
    assert "authorization" not in seen[0].headers


async def test_discord_webhook_stays_in_the_address_and_out_of_the_logs(caplog):
    seen: list[httpx.Request] = []

    def discord(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "1", "channel_id": "2"})

    hook = "123456789/AbC-dEf_123"
    action = _action("discord", "send_message", discord)
    await action._send(action._checked({"text": "hi"}), {"token": hook})
    assert seen[0].url.path == f"/api/webhooks/{hook}" and "authorization" not in seen[0].headers
    SecretUrlFilter.install()
    with caplog.at_level(logging.INFO, logger="httpx"):
        logging.getLogger("httpx").info("HTTP Request: POST %s", str(seen[0].url))
    assert "AbC-dEf_123" not in caplog.text


async def test_zoom_signs_in_with_account_credentials():
    seen: list[httpx.Request] = []

    def zoom(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "zoom.us":
            return httpx.Response(200, json={"access_token": "zm"})
        return httpx.Response(200, json={"meetings": []})

    secret = {"client_id": "cid", "client_secret": "cs", "account_id": "acc1"}
    action = _action("zoom", "list_meetings", zoom)
    SESSION_TOKENS.forget(action.manifest, secret)
    await action._send(action._checked({}), secret)
    login, call = seen
    assert login.url.params["account_id"] == "acc1" and login.headers["Authorization"].startswith("Basic ")
    assert call.url.path == "/v2/users/me/meetings" and call.headers["Authorization"] == "Bearer zm"


async def test_cloudflare_kv_writes_the_value_as_the_whole_body():
    seen: list[httpx.Request] = []

    def kv(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"success": True, "result": None})

    ids = {"account_id": "a" * 32, "namespace_id": "b" * 32}
    put = _action("cloudflare", "set_kv_value", kv)
    params = put._checked({**ids, "key": "contact:a/b", "value": '{"name": "Dana"}'})
    result = put._result(await put._send(params, {"token": "t"}), params)
    assert result["value"] == {"saved": True}
    request = seen[0]
    assert request.method == "PUT" and request.content == b'{"name": "Dana"}'
    assert request.headers["content-type"] == "text/plain" and request.url.raw_path.endswith(b"/values/contact%3Aa%2Fb")
    gone = _action("cloudflare", "delete_kv_value", kv)
    params = gone._checked({**ids, "key": "contact:1"})
    assert gone._result(await gone._send(params, {"token": "t"}), params)["value"] == {"deleted": True}
    assert seen[1].method == "DELETE"
