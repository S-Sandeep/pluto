# How to Modify Pluto Backend to Use JSON Storage Instead of MongoDB

This guide shows you how to modify the existing `server.py` to use a JSON file for storage instead of MongoDB. This allows you to preview and test the API without installing MongoDB.

## Overview

We'll replace the MongoDB client and database operations with a simple JSON file storage system that mimics the same interface.

## Step 1: Add JSON Storage Functions

Add these functions to the top of your `server.py` file (after the imports):

```python
import json
from pathlib import Path

# JSON Storage Setup
DUMMY_DB_PATH = Path(__file__).parent / "dummy.json"

def load_db():
    """Load the entire database from JSON file"""
    if DUMMY_DB_PATH.exists():
        with open(DUMMY_DB_PATH) as f:
            return json.load(f)
    # Return default structure if file doesn't exist
    return {
        "posts": [],
        "music_posts": [],
        "post_reactions": [],
        "music_reactions": [],
        "reports": [],
        "bot_posted": []
    }

def save_db(data):
    """Save the entire database to JSON file"""
    with open(DUMMY_DB_PATH, 'w') as f:
        json.dump(data, f, indent=2, default=str)

def get_collection(collection_name):
    """Get a collection from the database"""
    db = load_db()
    return db.get(collection_name, [])

def update_collection(collection_name, new_data):
    """Update a collection in the database"""
    db = load_db()
    db[collection_name] = new_data
    save_db(db)

# Mock collection objects that mimic Motor's interface
class MockCollection:
    def __init__(self, name):
        self.name = name
    
    async def find_one(self, query, projection=None):
        """Find one document matching query"""
        collection = get_collection(self.name)
        for doc in collection:
            match = True
            for key, value in query.items():
                if key not in doc or doc[key] != value:
                    match = False
                    break
            if match:
                # Apply projection (exclude _id field like in original)
                if projection and "_id" in projection and projection["_id"] == 0:
                    doc = doc.copy()
                    doc.pop("_id", None)
                return doc
        return None
    
    async def find(self, query=None):
        """Find all documents matching query"""
        if query is None:
            query = {}
        collection = get_collection(self.name)
        results = []
        for doc in collection:
            match = True
            for key, value in query.items():
                if key not in doc or doc[key] != value:
                    match = False
                    break
            if match:
                # Exclude _id field
                doc_copy = doc.copy()
                doc_copy.pop("_id", None)
                results.append(doc_copy)
        return results
    
    async def count_documents(self, query):
        """Count documents matching query"""
        results = await self.find(query)
        return len(results)
    
    async def insert_one(self, document):
        """Insert one document"""
        collection = get_collection(self.name)
        # Ensure document doesn't have _id (we'll use our own id field)
        doc_copy = document.copy()
        doc_copy.pop("_id", None)  # Remove MongoDB _id if present
        collection.append(doc_copy)
        update_collection(self.name, collection)
        
        # Return mock result object
        class MockResult:
            def __init__(self, doc_id):
                self.inserted_id = doc_id
        return MockResult(doc_copy.get("id", str(uuid.uuid4())))
    
    async def delete_one(self, query):
        """Delete one document matching query"""
        collection = get_collection(self.name)
        original_len = len(collection)
        new_collection = []
        deleted = False
        
        for doc in collection:
            match = True
            for key, value in query.items():
                if key not in doc or doc[key] != value:
                    match = False
                    break
            if match and not deleted:
                # Skip this document (delete it)
                deleted = True
                continue
            new_collection.append(doc)
        
        update_collection(self.name, new_collection)
        
        # Return mock result object
        class MockDeleteResult:
            def __init__(self, deleted_count):
                self.deleted_count = deleted_count
        return MockDeleteResult(1 if deleted else 0)
    
    async def update_one(self, query, update_dict):
        """Update one document matching query"""
        collection = get_collection(self.name)
        updated = False
        
        for i, doc in enumerate(collection):
            match = True
            for key, value in query.items():
                if key not in doc or doc[key] != value:
                    match = False
                    break
            if match:
                # Apply update
                if "$set" in update_dict:
                    for key, value in update_dict["$set"].items():
                        doc[key] = value
                if "$inc" in update_dict:
                    for key, value in update_dict["$inc"].items():
                        doc[key] = doc.get(key, 0) + value
                updated = True
                break
        
        if updated:
            update_collection(self.name, collection)
        
        # Return mock result object
        class MockUpdateResult:
            def __init__(self, modified_count):
                self.modified_count = modified_count
        return MockUpdateResult(1 if updated else 0)
    
    def create_index(self, *args, **kwargs):
        """Mock index creation (no-op for JSON storage)"""
        pass
```

## Step 2: Replace MongoDB Initialization

Find these lines in your `server.py` (around lines 33-38):

```python
ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]
```

Replace them with:

```python
ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# Initialize JSON storage instead of MongoDB
def init_db():
    """Initialize database with default collections"""
    db_data = load_db()
    # Ensure all expected collections exist
    expected_collections = ["posts", "music_posts", "post_reactions", "music_reactions", "reports", "bot_posted"]
    for coll in expected_collections:
        if coll not in db_data:
            db_data[coll] = []
    save_db(db_data)
    
    # Return mock database object
    class MockDatabase:
        def __init__(self):
            self.posts = MockCollection("posts")
            self.music_posts = MockCollection("music_posts")
            self.post_reactions = MockCollection("post_reactions")
            self.music_reactions = MockCollection("music_reactions")
            self.reports = MockCollection("reports")
            self.bot_posted = MockCollection("bot_posted")
    
    return MockDatabase()

# Initialize database
db = init_db()
```

## Step 3: Keep Everything Else the Same

All the rest of your code in `server.py` can remain exactly the same! The endpoints and all the database operations will work because:

1. We've replaced the `db` object with one that has the same interface
2. All the methods (`find_one`, `find`, `insert_one`, `update_one`, `delete_one`, `count_documents`, `create_index`) are available on our mock collections
3. They work asynchronously just like the original Motor methods

## Step 4: Create Initial dummy.json File

Make sure you have a `dummy.json` file in your backend directory with this content:

```json
{
  "posts": [],
  "music_posts": [],
  "post_reactions": [],
  "music_reactions": [],
  "reports": [],
  "bot_posted": []
}
```

## Step 5: Run the Server

You can now run your server normally:

```bash
cd backend
uvicorn server:app --reload --host 0.0.0.0 --port 8000
```

## Important Notes

1. **Persistence**: Your data will persist in `dummy.json` between server restarts
2. **Performance**: For small datasets (like in development/testing), this is perfectly fine
3. **Limitations**: This is meant for preview/testing only. For production, you should use MongoDB as originally intended
4. **Features**: All API endpoints should work the same way, including:
   - Creating posts and music posts
   - Adding reactions
   - Reporting content
   - Moderation functions
   - Translation features (if EMERGENT_LLM_KEY is provided)
   - Bot loops (if you uncomment them in startup)

## To Switch Back to MongoDB

Simply revert the changes in Step 2 and remove the JSON storage functions you added in Step 1, or keep both and use an environment variable to switch between them.

## Files Modified

1. `backend/server.py` - Added JSON storage functions and replaced MongoDB initialization
2. `backend/dummy.json` - Initial data file (create if it doesn't exist)

## Example Usage

Once the server is running, you can test endpoints at:
- http://localhost:8000/docs (Swagger UI)
- http://localhost:8000/ (health check)
- http://localhost:8000/api/topics (get topics list)

Your frontend should be able to connect to `http://localhost:8000` just like it would with the MongoDB version.