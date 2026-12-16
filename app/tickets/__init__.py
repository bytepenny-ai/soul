"""Ticket services the helpdesk can use (one driver each; see base.py)."""

from app.tickets.base import TicketDriver
from app.tickets.github import GithubTickets
from app.tickets.gitlab import GitlabTickets
from app.tickets.jira import JiraTickets
from app.tickets.zendesk import ZendeskTickets

DRIVERS: dict[str, type[TicketDriver]] = {
    d.connector: d for d in (GitlabTickets, ZendeskTickets, GithubTickets, JiraTickets)
}
