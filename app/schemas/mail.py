"""A system's email wording as the editor shows and saves it."""

from pydantic import BaseModel, Field


class EmailLanguageOut(BaseModel):
    lang: str
    subject: str
    text: str
    html: str = ""  # own HTML wording; empty: made from text
    custom: bool  # edited here; false: shipped wording
    shipped: bool  # shipped in this language (reset target)


class EmailOut(BaseModel):
    key: str
    title: str
    description: str
    placeholders: list[str]
    languages: list[EmailLanguageOut]


class EmailsOut(BaseModel):
    template: str
    title: str
    default_language: str  # the main language
    second_language: str = ""
    emails: list[EmailOut]


class MailPreviewIn(BaseModel):
    text: str = Field("", max_length=20_000)
    html: str = Field("", max_length=50_000)  # HTML wording shown with sample values
    email: str = Field("", max_length=64, pattern=r"^[\w\-]*$")  # whose placeholders it may use
    direction: str = Field("", pattern=r"^(|ltr|rtl)$")
    lang: str = Field("en", max_length=16, pattern=r"^[A-Za-z\-]*$")


class MailPreviewOut(BaseModel):
    html: str


class EmailIn(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=20_000)
    html: str = Field("", max_length=50_000)
