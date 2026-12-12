import base64
import json
import pytest
from careerflow.relationship_imports import RelationshipImports, parse_linkedin_csv
from careerflow.gmail_readonly import MESSAGES_URL

CSV = "Notes:\nOfficial connections export\n\nFirst Name,Last Name,URL,Email Address,Company,Position,Connected On\nCasey,Example,https://www.linkedin.com/in/casey-example/,private@example.com,Example,Engineer,01 Dec 2026\n"


def test_csv_minimizes_fields_and_does_not_infer_employment_or_known_relationship(tmp_path):
    service=RelationshipImports(tmp_path)
    first=service.import_linkedin_csv(CSV)
    contact=first["contacts"][0]
    assert contact["relationship_class"] == "LINKEDIN_CONNECTION"
    assert contact["current_employer_verified"] is False and not contact["relationship_confirmed"]
    assert "private@example.com" not in json.dumps(first)
    assert service.import_linkedin_csv(CSV)["cache_hit"]
    assert len(service.contacts()) == 1


def test_name_alone_cannot_merge_connections_across_export_rows():
    text="First Name,Last Name,Company,Position\nCasey,Example,Example,Engineer\nCasey,Example,Example,Engineer\n"
    result=parse_linkedin_csv(text)
    assert len(result["contacts"]) == 2
    assert len({c["id"] for c in result["contacts"]}) == 2


def test_exact_profile_urls_deduplicate_csv_rows():
    assert len(parse_linkedin_csv(CSV+CSV.splitlines()[-1]+"\n")["contacts"]) == 1


class Mail:
    def __init__(self,subject="Referral discussion",sender="Casey Example <casey@ramp.com>"):
        self.calls=[];self.subject=subject;self.sender=sender
    def _message_get(self,url,params):
        self.calls.append((url,params))
        if url == MESSAGES_URL:
            return {"messages":[{"id":"sample1","threadId":"thread1"}],"nextPageToken":"private-next-page"}
        return {"id":"sample1","threadId":"thread1","internalDate":"1796954400000","payload":{
            "mimeType":"text/plain","headers":[{"name":"Subject","value":self.subject},
            {"name":"From","value":self.sender},{"name":"To","value":"Candidate <candidate@personal.example>"}],
            "body":{"data":base64.urlsafe_b64encode(b"PRIVATE BODY NOT SENT TO A MODEL").decode()}}}


def approved(service):
    scope=service.scope("ramp","ramp.com",days=90,max_messages=5)
    service.approve_scope(scope,confirmed=True)
    return scope["scope_key"]


def test_company_scope_requires_exact_literal_approval_and_bounds(tmp_path):
    service=RelationshipImports(tmp_path,Mail())
    scope=service.scope("ramp","ramp.com",days=90,max_messages=5)
    with pytest.raises(ValueError):service.approve_scope(scope,confirmed=1)
    with pytest.raises(ValueError):service.sync_professional_history(scope["scope_key"])
    with pytest.raises(ValueError):service.scope("ramp","ramp.com",days=91)
    with pytest.raises(ValueError):service.scope("ramp","ramp.com) OR newer_than:1000d")
    with pytest.raises(ValueError):service.approve_scope({**scope,"days":89},confirmed=True)


def test_scoped_professional_sync_is_incremental_and_local_only(tmp_path):
    mail=Mail();service=RelationshipImports(tmp_path,mail)
    key=approved(service)
    first=service.sync_professional_history(key)
    second=service.sync_professional_history(key)
    assert first["professional_observations"] == 1 and first["messages_fetched"] == 1
    assert second["receipts_reused"] == 1 and second["messages_fetched"] == 0
    assert len(mail.calls)==3 and len(service.interactions())==1
    assert "newer_than:90d" in mail.calls[0][1]["q"] and "@ramp.com" in mail.calls[0][1]["q"]
    assert first["has_more"] and not first["history_complete"]
    assert not first["mailbox_mutations"] and not first["model_calls"]
    contact=service.contacts()[0]
    assert contact["relationship_class"] == "UNCONFIRMED_MATCH"
    assert not contact["current_employer_verified"] and not contact["relationship_confirmed"]
    assert "PRIVATE BODY" not in json.dumps(first)
    interaction=first["results"][0]["interaction"]
    assert interaction["confirmation_scope"] == "MESSAGE_EXISTENCE_ONLY"
    assert not interaction["referral_confirmed"] and not interaction["application_confirmed"]


@pytest.mark.parametrize("subject,sender",[("Weekend plans","Casey <casey@ramp.com>"),
    ("Referral discussion","Casey <casey@evilramp.com>"), ("Referral discussion","Casey <casey@other.com>")])
def test_gmail_result_is_rechecked_against_professional_scope(tmp_path,subject,sender):
    service=RelationshipImports(tmp_path,Mail(subject,sender))
    result=service.sync_professional_history(approved(service))
    assert result["messages_out_of_scope"] == 1
    assert not service.contacts() and not service.interactions()


def test_automated_company_mail_is_observed_without_inventing_a_contact(tmp_path):
    service=RelationshipImports(tmp_path,Mail(sender="Ramp Careers <no-reply@ramp.com>"))
    result=service.sync_professional_history(approved(service))
    assert result["professional_observations"] == 1 and result["contact_proposals"] == 0
