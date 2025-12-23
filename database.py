import motor.motor_asyncio
from config import settings

client = None
db = None


async def connect_db():
    """Connect to MongoDB"""
    global client, db
    try:
        client = motor.motor_asyncio.AsyncIOMotorClient(settings.mongodb_uri)
        db = client.get_database()
        # Verify connection
        await client.admin.command('ping')
        print("✓ Connected to MongoDB successfully")
        return db
    except Exception as e:
        print(f"✗ Error connecting to MongoDB: {e}")
        raise


async def close_db():
    """Close MongoDB connection"""
    global client
    if client is not None:
        client.close()
        print("✓ Closed MongoDB connection")


def get_db():
    """Get database instance"""
    return db
