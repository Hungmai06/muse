"""Configuration for an authorized, visibly rendered Muse integration."""
from __future__ import annotations
import json
from pathlib import Path
from urllib.parse import urlsplit
from pydantic import BaseModel, Field

class Mode(BaseModel):
    page_url: str = ""
    prompt_selector: str = ""
    prompt_fallbacks: list[str] = Field(default_factory=list)
    submit_selector: str = ""
    submit_fallbacks: list[str] = Field(default_factory=list)
    reference_selector: str = ""
    reference_fallbacks: list[str] = Field(default_factory=list)
    result_selector: str = ""
    result_fallbacks: list[str] = Field(default_factory=list)
    result_attribute: str = "src"
    download_open_selector: str = ""
    download_open_fallbacks: list[str] = Field(default_factory=list)
    download_more_selector: str = ""
    download_action_selector: str = ""
    download_action_fallbacks: list[str] = Field(default_factory=list)
    error_selector: str = ""
    limit_selector: str = ""
    ratio_selector: str = ""
    duration_selector: str = ""
    seconds: int = Field(default=600, ge=15, le=1800)

    def configured(self) -> bool:
        return all((self.page_url, self.prompt_selector, self.submit_selector))

class Settings(BaseModel):
    auth_url: str = "https://muse.ai/"
    workspace_url: str = ""
    new_chat_url: str = ""
    new_chat_selector: str = ""
    new_chat_fallbacks: list[str] = Field(default_factory=list)
    message_list_selector: str = ""
    assistant_message_selector: str = ""
    provider_hosts: list[str] = ["muse.ai", "www.muse.ai"]
    media_hosts: list[str] = ["muse.ai", "www.muse.ai"]
    ready_selector: str = ""
    ready_fallbacks: list[str] = Field(default_factory=list)
    login_required_selector: str = ""
    security_challenge_selector: str = ""
    login_button_selector: str = ""
    email_selector: str = ""
    email_next_selector: str = ""
    password_selector: str = ""
    password_submit_selector: str = ""
    otp_selector: str = ""
    otp_submit_selector: str = ""
    limit_selector: str = ""
    chromium_executable: str = ""
    generation_headless: bool = False
    image: Mode = Mode(page_url="https://muse.ai/", prompt_selector='textarea[aria-label="Message"]', submit_selector='button[aria-label="Send"]', reference_selector='input[type="file"]', seconds=240)
    video: Mode = Mode(page_url="https://muse.ai/", prompt_selector='textarea[aria-label="Message"]', submit_selector='button[aria-label="Send"]', reference_selector='input[type="file"]', seconds=600)
    text: Mode = Mode(page_url="https://muse.ai/", prompt_selector='textarea[aria-label="Message"]', submit_selector='button[aria-label="Send"]', reference_selector='input[type="file"]', seconds=180)
    max_media_mb: int = Field(default=100, ge=1, le=250)

    def valid_url(self, url: str, *, media: bool = False) -> bool:
        try:
            p = urlsplit(url)
            hosts = self.media_hosts if media else self.provider_hosts
            return p.scheme == "https" and p.hostname in hosts and not p.username and not p.password and p.port in (None, 443)
        except ValueError:
            return False

    def capabilities(self) -> dict:
        return {"browser_login": bool(self.auth_url and self.valid_url(self.auth_url)),
                "verify_session": bool(self.workspace_url and self.ready_selector and self.valid_url(self.workspace_url)),
                "image": self.image.configured() and bool(self.ready_selector) and self.valid_url(self.image.page_url),
                "video": self.video.configured() and bool(self.ready_selector) and self.valid_url(self.video.page_url),
                "text": self.text.configured() and bool(self.ready_selector) and self.valid_url(self.text.page_url),
                "image_result": bool(self.image.result_selector),
                "video_result": bool(self.video.result_selector),
                "automatic_login_fields": bool(self.email_selector and self.email_next_selector and self.password_selector and self.password_submit_selector),
                "otp_in_gateway": bool(self.otp_selector and self.otp_submit_selector)}

def load_settings(path: Path) -> Settings:
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    return Settings.model_validate(data)
