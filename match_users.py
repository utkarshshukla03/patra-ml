import firebase_admin
from firebase_admin import credentials, firestore, auth
from datetime import datetime

def get_or_create_auth_user(email, password, display_name):
    try:
        user = auth.get_user_by_email(email)
        print(f"[*] Auth user already exists for {email} (UID: {user.uid})")
        return user.uid
    except auth.UserNotFoundError:
        user = auth.create_user(
            email=email,
            password=password,
            display_name=display_name
        )
        print(f"[+] Created new Auth user for {email} (UID: {user.uid})")
        return user.uid

def ensure_firestore_user(db, uid, email, name, username, gender, photo_url, bio):
    user_ref = db.collection('users').document(uid)
    doc = user_ref.get()
    
    user_data = {
        'uid': uid,
        'email': email,
        'name': name,
        'username': username,
        'gender': gender,
        'photoUrl': photo_url,
        'photoUrls': [photo_url],
        'bio': bio,
        'age': 21,
        'location': 'Thapar University, Patiala',
        'interests': ['Reading', 'Coding', 'Music'],
        'dateOfBirth': datetime(2005, 1, 1),
        'createdAt': firestore.SERVER_TIMESTAMP,
        'updatedAt': firestore.SERVER_TIMESTAMP,
    }
    
    if not doc.exists:
        user_ref.set(user_data)
        print(f"[+] Created Firestore user profile for {name} ({username})")
    else:
        # Update name and photos to ensure they are valid for rendering
        user_ref.update({
            'photoUrl': photo_url,
            'photoUrls': [photo_url],
            'name': name,
            'username': username
        })
        print(f"[*] Updated existing Firestore user profile for {name} ({username})")
        
    return user_ref.get().to_dict()

def create_mutual_match(db, user1_uid, user2_uid, user1_data, user2_data):
    # Check if match already exists
    matches_ref = db.collection('matches')
    
    # Try finding existing match
    existing_matches = matches_ref.where('users', 'array_contains', user1_uid).stream()
    match_doc = None
    for m in existing_matches:
        data = m.to_dict()
        if user2_uid in data.get('users', []):
            match_doc = m
            break
            
    if match_doc is not None:
        print(f"[*] Match already exists with ID: {match_doc.id}")
        return match_doc.id
        
    # Create new match document
    match_data = {
        'users': [user1_uid, user2_uid],
        'user1Id': user1_uid,
        'user2Id': user2_uid,
        'matchedAt': firestore.SERVER_TIMESTAMP,
        'user1Data': {
            'name': user1_data.get('name', 'User 1'),
            'photo': user1_data.get('photoUrl', 'https://via.placeholder.com/150'),
            'bio': user1_data.get('bio', ''),
        },
        'user2Data': {
            'name': user2_data.get('name', 'User 2'),
            'photo': user2_data.get('photoUrl', 'https://via.placeholder.com/150'),
            'bio': user2_data.get('bio', ''),
        },
        'isActive': True,
        'lastMessage': 'You matched! Say hello.',
        'lastMessageAt': firestore.SERVER_TIMESTAMP,
    }
    
    new_match_ref = matches_ref.document()
    new_match_ref.set(match_data)
    print(f"[+] Successfully created new match between {user1_data['name']} and {user2_data['name']} (Match ID: {new_match_ref.id})")
    return new_match_ref.id

def send_welcome_message(db, match_id, sender_uid, receiver_uid, sender_name, content):
    messages_ref = db.collection('matches').document(match_id).collection('messages')
    
    # Check if there are already messages
    existing_messages = list(messages_ref.limit(1).stream())
    if existing_messages:
        print("[*] Messages already exist in this thread. Skipping welcome message.")
        return
        
    message_data = {
        'senderId': sender_uid,
        'receiverId': receiver_uid,
        'senderName': sender_name,
        'content': content,
        'timestamp': firestore.SERVER_TIMESTAMP,
        'isRead': False,
        'type': 'text'
    }
    
    messages_ref.add(message_data)
    print(f"[+] Sent welcome message from {sender_name}: '{content}'")

def main():
    # Initialize Firebase Admin
    cred = credentials.Certificate("firebase-adminsdk.json")
    firebase_admin.initialize_app(cred)
    db = firestore.client()
    
    print("[*] Starting testing configuration for Shukla & Annshi...")
    
    # 1. Ensure Auth Users exist
    shukla_email = "shukla@thapar.edu"
    annshi_email = "annshi@thapar.edu"
    test_password = "password123"
    
    shukla_uid = get_or_create_auth_user(shukla_email, test_password, "Shukla")
    annshi_uid = get_or_create_auth_user(annshi_email, test_password, "Annshi")
    
    # 2. Ensure Firestore profiles exist
    shukla_photo = "https://images.unsplash.com/photo-1500648767791-00dcc994a43e" # High quality male portrait
    annshi_photo = "https://images.unsplash.com/photo-1534528741775-53994a69daeb" # High quality female portrait
    
    shukla_data = ensure_firestore_user(
        db, 
        uid=shukla_uid,
        email=shukla_email,
        name="Shukla",
        username="shukla",
        gender="Male",
        photo_url=shukla_photo,
        bio="Senior software engineer at Thapar. Coding and coffee are my life."
    )
    
    annshi_data = ensure_firestore_user(
        db,
        uid=annshi_uid,
        email=annshi_email,
        name="Annshi",
        username="annshi",
        gender="Female",
        photo_url=annshi_photo,
        bio="Studying computer science at Thapar. Love design, UI/UX, and real-time tech."
    )
    
    # 3. Create Mutual Match
    match_id = create_mutual_match(db, shukla_uid, annshi_uid, shukla_data, annshi_data)
    
    # 4. Seed Welcome Message from Shukla
    send_welcome_message(
        db, 
        match_id=match_id, 
        sender_uid=shukla_uid, 
        receiver_uid=annshi_uid, 
        sender_name="Shukla", 
        content="Hey Annshi! Nice to match with you. Let's test this beautiful real-time chatting system!"
    )
    
    print("\n[✔] SUCCESS: Setup complete! Both users are matched and ready to chat.")
    print(f"    - Shukla login: {shukla_email} | Password: {test_password}")
    print(f"    - Annshi login: {annshi_email} | Password: {test_password}")

if __name__ == "__main__":
    main()
