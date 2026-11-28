import json
import boto3

REGION = "ap-south-1"
ENDPOINT = "http://127.0.0.1:5000"

BUCKET_NAME = "signalops-ai-local-raw-incidents"
TABLE_NAME = "signalops-ai-local-incidents"
QUEUE_NAME = "signalops-ai-local-incident-queue"
DLQ_NAME = "signalops-ai-local-incident-dlq"

session = boto3.Session(
    aws_access_key_id="testing",
    aws_secret_access_key="testing",
    region_name=REGION,
)

s3 = session.client("s3", endpoint_url=ENDPOINT)
dynamodb = session.client("dynamodb", endpoint_url=ENDPOINT)
sqs = session.client("sqs", endpoint_url=ENDPOINT)

# 1. Create S3 bucket
existing_buckets = [
    bucket["Name"]
    for bucket in s3.list_buckets().get("Buckets", [])
]

if BUCKET_NAME not in existing_buckets:
    s3.create_bucket(
        Bucket=BUCKET_NAME,
        CreateBucketConfiguration={
            "LocationConstraint": REGION
        },
    )

print(f"S3 bucket ready: {BUCKET_NAME}")

# 2. Create DynamoDB table
existing_tables = dynamodb.list_tables()["TableNames"]

if TABLE_NAME not in existing_tables:
    dynamodb.create_table(
        TableName=TABLE_NAME,
        AttributeDefinitions=[
            {
                "AttributeName": "incidentId",
                "AttributeType": "S",
            }
        ],
        KeySchema=[
            {
                "AttributeName": "incidentId",
                "KeyType": "HASH",
            }
        ],
        BillingMode="PAY_PER_REQUEST",
    )

    dynamodb.get_waiter("table_exists").wait(
        TableName=TABLE_NAME
    )

print(f"DynamoDB table ready: {TABLE_NAME}")

# 3. Create dead-letter queue
dlq_response = sqs.create_queue(
    QueueName=DLQ_NAME,
    Attributes={
        "MessageRetentionPeriod": "1209600",
    },
)

dlq_url = dlq_response["QueueUrl"]

dlq_attributes = sqs.get_queue_attributes(
    QueueUrl=dlq_url,
    AttributeNames=["QueueArn"],
)

dlq_arn = dlq_attributes["Attributes"]["QueueArn"]

print(f"SQS dead-letter queue ready: {DLQ_NAME}")

# 4. Create main queue with DLQ redrive configuration
redrive_policy = {
    "deadLetterTargetArn": dlq_arn,
    "maxReceiveCount": "3",
}

queue_response = sqs.create_queue(
    QueueName=QUEUE_NAME,
    Attributes={
        "VisibilityTimeout": "540",
        "RedrivePolicy": json.dumps(redrive_policy),
    },
)

queue_url = queue_response["QueueUrl"]

print(f"SQS main queue ready: {QUEUE_NAME}")

# 5. Display configuration
print("\nLOCAL RESOURCE CONFIGURATION")
print("-----------------------------")
print(f"Region: {REGION}")
print(f"Bucket: {BUCKET_NAME}")
print(f"Table: {TABLE_NAME}")
print(f"Queue URL (host): {queue_url}")
print(
    "Queue URL (Docker): "
    + queue_url.replace("127.0.0.1", "host.docker.internal")
)
print(f"DLQ URL: {dlq_url}")
print("\nAll local resources initialized successfully.")
