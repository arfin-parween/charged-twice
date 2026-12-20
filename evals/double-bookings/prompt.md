---
tags: [skill-creator]
max_turns: 40
timeout_seconds: 1800
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

members keep complaining they got booked twice into the same class and got two confirmation emails, usually when they're on the gym wifi. our app retries POST /bookings when a request times out or the connection drops. code is bookings.py. we can ship an app update that sends extra headers if that helps. note a member CAN book the same class on different dates later (class_id is the slot though)

Input files: bookings.py
