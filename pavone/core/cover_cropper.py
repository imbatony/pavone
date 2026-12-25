from math import ceil
from pathlib import Path
from shutil import copyfile

from PIL import Image, ImageOps

from ..config.settings import Config
from ..models import OperationItem
from .base import Operator


def crop_right_cover(image: Image.Image) -> Image.Image:
    """从双面封套中截取右侧正封，排除中间书脊，保留完整高度。"""
    width, height = image.size
    if width < height * 1.4:
        return image.copy()

    # 正封宽高比约为 7:10，较窄的封套至少留出 6% 的书脊宽度。
    cover_width = min(round(height * 0.7), ceil(width * 0.47))
    return image.crop((width - cover_width, 0, width, height))


class CoverCropper(Operator):
    def __init__(self, config: Config) -> None:
        super().__init__(config, "CoverCropper")

    def execute(self, item: OperationItem) -> bool:
        source = item.get_source_path()
        target = item.get_target_path()
        if not source or not target or Path(source).resolve() == Path(target).resolve():
            self.logger.error("裁剪封面需要不同的横图源路径和封面目标路径")
            return False

        try:
            with Image.open(source) as original:
                image = ImageOps.exif_transpose(original)
                cover = crop_right_cover(image)
                if original.format == "JPEG" and cover.size == original.size:
                    copyfile(source, target)
                else:
                    cover.convert("RGB").save(target, format="JPEG", quality=95)
            return True
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            self.logger.error(f"从横图生成封面失败: {exc}")
            return False
