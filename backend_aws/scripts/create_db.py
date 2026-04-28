import boto3
import time
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def create_amfi_table():
    dynamodb = boto3.client('dynamodb', region_name='ap-south-1')
    table_name = 'mfAmfiNav'
    
    try:
        # Check if table exists
        dynamodb.describe_table(TableName=table_name)
        logger.info(f"Table {table_name} already exists.")
        return
    except dynamodb.exceptions.ResourceNotFoundException:
        logger.info(f"Creating table {table_name}...")
        
        try:
            dynamodb.create_table(
                TableName=table_name,
                KeySchema=[
                    {'AttributeName': 'scheme_code', 'KeyType': 'HASH'}
                ],
                AttributeDefinitions=[
                    {'AttributeName': 'scheme_code', 'AttributeType': 'S'},
                    {'AttributeName': 'fetched_at_date', 'AttributeType': 'S'}
                ],
                GlobalSecondaryIndexes=[
                    {
                        'IndexName': 'FetchedAtDateIndex',
                        'KeySchema': [
                            {'AttributeName': 'fetched_at_date', 'KeyType': 'HASH'}
                        ],
                        'Projection': {
                            'ProjectionType': 'ALL'
                        },
                        'ProvisionedThroughput': {
                            'ReadCapacityUnits': 5,
                            'WriteCapacityUnits': 5
                        }
                    }
                ],
                ProvisionedThroughput={
                    'ReadCapacityUnits': 5,
                    'WriteCapacityUnits': 10
                }
            )
            
            logger.info(f"Waiting for table {table_name} to be created...")
            waiter = dynamodb.get_waiter('table_exists')
            waiter.wait(TableName=table_name)
            logger.info(f"Table {table_name} created successfully.")
            
        except Exception as e:
            logger.error(f"Error creating table: {e}")

if __name__ == "__main__":
    create_amfi_table()
