"""Validate an image supplied inline to the local chat endpoint."""

import base64
import binascii
from io import BytesIO
from typing import Literal

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_IMAGE_BYTES = 10 * 1024 * 1024
IMAGE_PROMPT = "请查看这张图片。"
FORMATS = {
    "data:image/png;base64": "PNG",
    "data:image/jpeg;base64": "JPEG",
    "data:image/webp;base64": "WEBP",
}


class ChatImage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255)
    data_url: str = Field(max_length=32 + 4 * ((MAX_IMAGE_BYTES + 2) // 3), repr=False)

    @field_validator("data_url")
    @classmethod
    def valid_image(cls, value: str) -> str:
        prefix, _, payload = value.partition(",")
        if prefix not in FORMATS:
            raise ValueError("请选择 PNG、JPEG 或 WebP 图片")
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("图片编码无效") from exc
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("图片超过 10 MiB")
        try:
            with Image.open(BytesIO(raw), formats=[FORMATS[prefix]]) as image:
                image.verify()
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("图片已损坏或文件格式不匹配") from exc
        return value

    def user_content(self, text: str, mode: Literal["vision", "text_only"]):
        if mode == "vision":
            return [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": self.data_url}},
            ]
        return f"{text}\n\n（本轮附有图片，当前模型只能读取文字。请仅依据文字和查询结果回答。）"
