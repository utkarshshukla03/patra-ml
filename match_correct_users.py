import firebase_admin
from firebase_admin import credentials, firestore, auth

def create_match_if_not_exists(db, user1_uid, user2_uid, user1_data, user2_data):
    matches_ref = db.collection('matches')
    
    # Try to find existing match
    existing_matches = matches_ref.where('users', 'array_contains', user1_uid).stream()
    match_id = None
    for m in existing_matches:
        data = m.to_dict()
        if user2_uid in data.get('users', []):
            match_id = m.id
            break
            
    if match_id is not None:
        print(f"[*] Match already exists between {user1_data.get('name')} and {user2_data.get('name')} with ID: {match_id}")
        return match_id
        
    # Create new match document
    match_data = {
        'users': [user1_uid, user2_uid],
        'user1Id': user1_uid,
        'user2Id': user2_uid,
        'matchedAt': firestore.SERVER_TIMESTAMP,
        'user1Data': {
            'name': user1_data.get('name', 'User 1'),
            'photo': user1_data.get('photoUrl') or (user1_data.get('photoUrls') and user1_data['photoUrls'][0]) or 'https://images.unsplash.com/photo-1500648767791-00dcc994a43e',
            'bio': user1_data.get('bio', ''),
        },
        'user2Data': {
            'name': user2_data.get('name', 'User 2'),
            'photo': user2_data.get('photoUrl') or (user2_data.get('photoUrls') and user2_data['photoUrls'][0]) or 'https://images.unsplash.com/photo-1534528741775-53994a69daeb',
            'bio': user2_data.get('bio', ''),
        },
        'isActive': True,
        'lastMessage': 'You matched! Say hello.',
        'lastMessageAt': firestore.SERVER_TIMESTAMP,
    }
    
    new_match_ref = matches_ref.document()
    new_match_ref.set(match_data)
    print(f"[+] Successfully matched {user1_data.get('name')} and {user2_data.get('name')}! (Match ID: {new_match_ref.id})")
    return new_match_ref.id

def send_welcome_message(db, match_id, sender_uid, receiver_uid, sender_name, content):
    messages_ref = db.collection('matches').document(match_id).collection('messages')
    
    # Check if there are already messages
    existing_messages = list(messages_ref.limit(1).stream())
    if existing_messages:
        print(f"[*] Messages already exist for Match {match_id}. Skipping welcome message.")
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
    cred = credentials.Certificate("firebase-adminsdk.json")
    firebase_admin.initialize_app(cred)
    db = firestore.client()
    
    print("[*] Starting correct match creation between Shukla accounts and Anshi...")
    
    # Target User IDs
    # 1. Anshi
    anshi_uid = "uUYBwVBd76ebkHxpp1k3oycyrNI3"
    # 2. Shukla 1 (shukla@thapar.edu)
    shukla1_uid = "WheidQibjhZtBXq9Pw63yFXGl1x2"
    # 3. Shukla 2 (shukla_mca24@thapar.edu)
    shukla2_uid = "nBXMJmQW96dKt5X9qpoxFZGrzM22"
    
    anshi_doc = db.collection('users').document(anshi_uid).get()
    shukla1_doc = db.collection('users').document(shukla1_uid).get()
    shukla2_doc = db.collection('users').document(shukla2_uid).get()
    
    if not anshi_doc.exists:
        print("[!] Error: Anshi profile not found in Firestore. Let's create it with valid defaults.")
        anshi_ref = db.collection('users').document(anshi_uid)
        anshi_ref.set({
            'uid': anshi_uid,
            'email': 'anshi@thapar.edu',
            'name': 'Anshi',
            'username': 'anshi',
            'photoUrl': 'https://images.unsplash.com/photo-1534528741775-53994a69daeb',
            'photoUrls': ['https://images.unsplash.com/photo-1534528741775-53994a69daeb'],
            'gender': 'Female',
            'bio': 'Studying at Thapar University.',
            'age': 21,
            'location': 'Thapar University, Patiala',
        })
        anshi_doc = anshi_ref.get()
        
    anshi_data = anshi_doc.to_dict()
    
    # If Anshi has placeholder or empty name/photo, let's update them to high quality so UI loads beautifully!
    if not anshi_data.get('name') or anshi_data.get('name') == 'A.' or anshi_data.get('name') == '.':
        db.collection('users').document(anshi_uid).update({'name': 'Anshi'})
        anshi_data['name'] = 'Anshi'
    if not anshi_data.get('photoUrl'):
        photo = 'https://images.unsplash.com/photo-1534528741775-53994a69daeb'
        db.collection('users').document(anshi_uid).update({'photoUrl': photo, 'photoUrls': [photo]})
        anshi_data['photoUrl'] = photo
        anshi_data['photoUrls'] = [photo]
        
    shukla1_data = shukla1_doc.to_dict() if shukla1_doc.exists else {}
    shukla2_data = shukla2_doc.to_dict() if shukla2_doc.exists else {}
    
    # --- Match 1: Shukla 1 + Anshi ---
    if shukla1_data:
        match1_id = create_match_if_not_exists(db, shukla1_uid, anshi_uid, shukla1_data, anshi_data)
        send_welcome_message(
            db, 
            match_id=match1_id,
            sender_uid=shukla1_uid,
            receiver_uid=anshi_uid,
            sender_name="Shukla",
            content="Hey Anshi! Nice to match with you. Let's test our real-time chat screen!"
        )
        
    # --- Match 2: Shukla 2 + Anshi ---
    if shukla2_data:
        match2_id = create_match_if_not_exists(db, shukla2_uid, anshi_uid, shukla2_data, anshi_data)
        send_welcome_message(
            db, 
            match_id=match2_id,
            sender_uid=shukla2_uid,
            receiver_uid=anshi_uid,
            sender_name="shukla03",
            content="Hey Anshi! This is shukla03. Let's verify that the real-time chatting functions perfectly here!"
        )
        
    # --- Clean up the wrong user 'annshi@thapar.edu' ---
    print("\n[*] Cleaning up legacy/incorrect draft entries...")
    
    # Find matching users for 'annshi_thapar_edu'
    legacy_auth_uid = None
    try:
        legacy_auth = auth.get_user_by_email('annshi@thapar.edu')
        legacy_auth_uid = legacy_auth.uid
        auth.delete_user(legacy_auth_uid)
        print(f"[x] Deleted legacy Auth user: annshi@thapar.edu ({legacy_auth_uid})")
    except Exception as e:
        pass
        
    # Find any Firestore profile for legacy uid 'annshi_thapar_edu' or created ones
    legacy_ref = db.collection('users').document('annshi_thapar_edu')
    if legacy_ref.get().exists:
        legacy_ref.delete()
        print("[x] Deleted legacy Firestore profile: annshi_thapar_edu")
        
    if legacy_auth_uid:
        legacy_ref2 = db.collection('users').document(legacy_auth_uid)
        if legacy_ref2.get().exists:
            legacy_ref2.delete()
            print(f"[x] Deleted legacy Firestore profile: {legacy_auth_uid}")
            
    # Delete legacy matches involving 'annshi_thapar_edu' or legacy_auth_uid
    matches_stream = db.collection('matches').stream()
    for m in matches_stream:
        data = m.to_dict()
        users_list = data.get('users', [])
        if 'annshi_thapar_edu' in users_list or (legacy_auth_uid and legacy_auth_uid in users_list):
            db.collection('matches').document(m.id).delete()
            print(f"[x] Deleted legacy match: {m.id}")

    print("\n[SUCCESS] Correct match setup complete!")

if __name__ == "__main__":
    main()
