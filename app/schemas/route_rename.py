"""Renaming an AI route and mending references to missing ones."""

from pydantic import BaseModel, Field

ROUTE_NAME = r"^[\w.:/\-]+$"  # as a route name (RouteIn)


class RouteRenameIn(BaseModel):
    from_name: str = Field(min_length=1, max_length=255)  # may be a name no route has
    to_name: str = Field(min_length=1, max_length=100, pattern=ROUTE_NAME)


class RepointedOut(BaseModel):
    workflows: list[str]  # each got a new version
    routes: list[str]  # whose fallbacks named it
    keys: list[str]  # keys that allowed it
    systems: list[str]  # deployed systems naming it
    default_route: bool  # it was the default route
    renamed: bool  # False: only missing references were mended


class MissingRouteOut(BaseModel):
    name: str
    workflows: list[str]
    routes: list[str]
    keys: list[str]
    systems: list[str]
    default_route: bool
