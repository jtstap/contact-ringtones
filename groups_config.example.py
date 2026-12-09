"""
Template for groups_config.py (gitignored, never committed).

Copy this file to groups_config.py and edit it for your own groups.
set_group_ringtones.py imports GROUPS_CONFIG from groups_config.py and
refuses to run without it, so your real group names never end up in this
repo or its git history.

Each entry is: (display name, priority, how-to-find-the-label, reference contact name)
  - priority: lower number wins when a contact is in more than one group.
  - how-to-find-the-label:
      {"resourceName": "contactGroups/<slug>"} for one of Google's built-in
      groups - the fixed slugs are family, friends, starred, coworkers
      (the *display* name can be anything, in any language - "family" shows
      as "Gezin" in a Dutch-language account, for example, but the slug
      stays the same).
      {"name": "<your label>"} (case-insensitive) for a label you created
      yourself in Google Contacts.
  - reference contact name: the "zz Ringtone <Group>" contact you create and
    assign a built-in ringtone to by hand - its ringtone gets copied onto
    every member of that group. See README "Setup".
"""
GROUPS_CONFIG = [
    ("Family", 1, {"resourceName": "contactGroups/family"}, "zz Ringtone Family"),
    ("VIP", 2, {"name": "vip"}, "zz Ringtone VIP"),
    ("Friends", 3, {"resourceName": "contactGroups/friends"}, "zz Ringtone Friends"),
]
