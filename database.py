import motor.motor_asyncio
from config import settings

client = None
db = None


async def connect_db():
    """Connect to MongoDB"""
    global client, db
    try:
        client = motor.motor_asyncio.AsyncIOMotorClient(settings.mongodb_uri)
        db = client[settings.mongodb_db_name]
        # Verify connection
        await client.admin.command('ping')
        print("✓ Connected to MongoDB successfully")

        # --- JSON Schema validators for critical collections ---
        try:
            existing = await db.list_collection_names()

            # DocChange schema
            docchanges_schema = {
                "bsonType": "object",
                "required": [
                    "changeEventId",
                    "workspaceId",
                    "filePath",
                    "originalContent",
                    "suggestedContent",
                    "patches",
                    "affectedChunks",
                    "status",
                    "createdAt",
                ],
                "properties": {
                    "changeEventId": {"bsonType": "objectId"},
                    "workspaceId": {"bsonType": "objectId"},
                    "filePath": {"bsonType": "string"},
                    "originalContent": {"bsonType": "string"},
                    "suggestedContent": {"bsonType": "string"},
                    "finalContent": {"bsonType": ["string", "null"]},
                    "patches": {
                        "bsonType": "array",
                        "items": {
                            "bsonType": "object",
                            "required": ["search", "replace"],
                            "properties": {
                                "search": {"bsonType": "string"},
                                "replace": {"bsonType": "string"},
                            },
                        },
                    },
                    "affectedChunks": {
                        "bsonType": "array",
                        "items": {"bsonType": ["int", "long", "double"]},
                    },
                    "status": {
                        "bsonType": "string",
                        "enum": ["pending", "edited", "reviewed"]
                    },
                    "hasBeenReviewed": {"bsonType": "bool"},
                    "createdAt": {"bsonType": "date"},
                    "updatedAt": {"bsonType": "date"},
                },
            }

            # ChangeEvent schema
            changeevent_schema = {
                "bsonType": "object",
                "required": ["workspaceId", "repoId", "branch", "commits", "status", "automationMode", "type", "createdAt"],
                "properties": {
                    "workspaceId": {"bsonType": "objectId"},
                    "repoId": {"bsonType": "objectId"},
                    "branch": {"bsonType": "string"},
                    "commits": {
                        "bsonType": "array",
                        "items": {
                            "bsonType": "object",
                            "required": ["sha", "message"],
                            "properties": {
                                "sha": {"bsonType": "string"},
                                "message": {"bsonType": "string"},
                                "added": {"bsonType": "array", "items": {"bsonType": "string"}},
                                "modified": {"bsonType": "array", "items": {"bsonType": "string"}},
                                "removed": {"bsonType": "array", "items": {"bsonType": "string"}},
                            },
                        },
                    },
                    "outdatedDocs": {"bsonType": "array", "items": {"bsonType": "string"}},
                    "potentiallyOutdatedDocs": {"bsonType": "array", "items": {"bsonType": "string"}},
                    "summary": {"bsonType": "string"},
                    "status": {"bsonType": "string", "enum": ["pending", "processing", "skipped", "completed", "failed"]},
                    "automationMode": {"bsonType": "string", "enum": ["pull-request", "suggest-only"]},
                    "type": {"bsonType": "string", "enum": ["doc-only", "code-only", "mixed"]},
                    "pullRequestUrl": {"bsonType": ["string", "null"]},
                    "createdAt": {"bsonType": "date"},
                    "updatedAt": {"bsonType": "date"},
                },
            }

            # DocEmbedding schema
            docembedding_schema = {
                "bsonType": "object",
                "required": ["workspaceId", "filePath", "chunkContent", "embedding", "chunkIndex", "createdAt"],
                "properties": {
                    "workspaceId": {"bsonType": "objectId"},
                    "filePath": {"bsonType": "string"},
                    "chunkContent": {"bsonType": "string"},
                    "embedding": {"bsonType": "array", "items": {"bsonType": ["double", "int", "long", "decimal"]}},
                    "header": {"bsonType": ["string", "null"]},
                    "headerLevel": {"bsonType": ["int", "null"]},
                    "chunkIndex": {"bsonType": "int"},
                    "createdAt": {"bsonType": "date"},
                    "updatedAt": {"bsonType": "date"},
                },
            }

            async def ensure_validator(name: str, schema: dict):
                try:
                    if name in existing:
                        # Update validator using collMod
                        await db.command({
                            "collMod": name,
                            "validator": {"$jsonSchema": schema},
                            "validationLevel": "moderate",
                        })
                        print(f"Updated validator for collection: {name}")
                    else:
                        # Create collection with validator
                        await db.create_collection(name, validator={"$jsonSchema": schema}, validationLevel="moderate")
                        print(f"Created collection with validator: {name}")
                except Exception as e:
                    # Non-fatal: log and continue. Some MongoDB deployments may not allow collMod.
                    print(f"Could not apply validator for {name}: {e}")

            await ensure_validator("docchanges", docchanges_schema)
            await ensure_validator("changeevents", changeevent_schema)
            await ensure_validator("docembeddings", docembedding_schema)

        except Exception as e:
            print(f"Error while ensuring collection validators: {e}")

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
