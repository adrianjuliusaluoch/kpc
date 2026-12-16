# Plain S3 access to the Hugging Face bucket (used by maintain.py and reset.py)
import boto3
from botocore.config import Config

import config


def client():
    return boto3.client(
        "s3",
        endpoint_url=f"https://s3.hf.co/{config.HF_NAMESPACE}",
        aws_access_key_id=config.HF_S3_KEY_ID,
        aws_secret_access_key=config.HF_S3_SECRET,
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )
