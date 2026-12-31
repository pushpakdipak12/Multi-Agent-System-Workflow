-- Generated from app/models.py by scripts/export_schema.py

CREATE TABLE clinics (
	id VARCHAR(40) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	kind VARCHAR(40) NOT NULL, 
	city VARCHAR(60) NOT NULL, 
	address VARCHAR(255) NOT NULL, 
	phone VARCHAR(20) NOT NULL, 
	timezone VARCHAR(40) NOT NULL, 
	languages VARCHAR(80) NOT NULL, 
	cancel_notice_hours INTEGER NOT NULL, 
	min_lead_minutes INTEGER NOT NULL, 
	booking_window_days INTEGER NOT NULL, 
	is_demo BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE calendar_sync (
	clinic_id VARCHAR(40) NOT NULL, 
	calendar_id VARCHAR(255) NOT NULL, 
	last_pull_at TIMESTAMP WITHOUT TIME ZONE, 
	last_push_at TIMESTAMP WITHOUT TIME ZONE, 
	blocked_slots INTEGER NOT NULL, 
	conflicts TEXT NOT NULL, 
	last_error TEXT NOT NULL, 
	PRIMARY KEY (clinic_id), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id)
);

CREATE TABLE chat_activity (
	clinic_id VARCHAR(40) NOT NULL, 
	phone VARCHAR(20) NOT NULL, 
	last_inbound_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (clinic_id, phone), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id)
);

CREATE TABLE doctors (
	id SERIAL NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	role VARCHAR(40) NOT NULL, 
	qualification VARCHAR(120) NOT NULL, 
	languages VARCHAR(80) NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id)
);

CREATE INDEX ix_doctors_clinic_id ON doctors (clinic_id);

CREATE TABLE handoffs (
	id SERIAL NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	thread_id VARCHAR(80) NOT NULL, 
	phone VARCHAR(20) NOT NULL, 
	kind VARCHAR(20) NOT NULL, 
	reason TEXT NOT NULL, 
	patient_message TEXT NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	answered_at TIMESTAMP WITHOUT TIME ZONE, 
	staff_reply TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id)
);

CREATE INDEX ix_handoffs_clinic_id ON handoffs (clinic_id);

CREATE INDEX ix_handoffs_thread_id ON handoffs (thread_id);

CREATE TABLE services (
	id SERIAL NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	code VARCHAR(40) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	category VARCHAR(60) NOT NULL, 
	duration_min INTEGER NOT NULL, 
	price_inr INTEGER NOT NULL, 
	price_note VARCHAR(160) NOT NULL, 
	description TEXT NOT NULL, 
	bookable_in_chat BOOLEAN NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (clinic_id, code), 
	CONSTRAINT ck_service_duration CHECK (duration_min > 0 AND duration_min %% 15 = 0), 
	CONSTRAINT ck_service_price CHECK (price_inr >= 0), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id)
);

CREATE INDEX ix_services_clinic_id ON services (clinic_id);

CREATE TABLE breaks (
	id SERIAL NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	weekday INTEGER, 
	start_time TIME WITHOUT TIME ZONE NOT NULL, 
	end_time TIME WITHOUT TIME ZONE NOT NULL, 
	label VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_break_order CHECK (end_time > start_time), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (id)
);

CREATE INDEX ix_breaks_doctor_id ON breaks (doctor_id);

CREATE TABLE doctor_services (
	doctor_id INTEGER NOT NULL, 
	service_id INTEGER NOT NULL, 
	PRIMARY KEY (doctor_id, service_id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (id), 
	FOREIGN KEY(service_id) REFERENCES services (id)
);

CREATE TABLE holidays (
	id SERIAL NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	doctor_id INTEGER, 
	day DATE NOT NULL, 
	reason VARCHAR(120) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (id)
);

CREATE INDEX ix_holidays_clinic_id ON holidays (clinic_id);

CREATE TABLE patients (
	id SERIAL NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	phone VARCHAR(20) NOT NULL, 
	preferred_language VARCHAR(10) NOT NULL, 
	preferred_doctor_id INTEGER, 
	preferred_time VARCHAR(12), 
	remember BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (clinic_id, phone), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id), 
	FOREIGN KEY(preferred_doctor_id) REFERENCES doctors (id)
);

CREATE INDEX ix_patients_clinic_id ON patients (clinic_id);

CREATE TABLE working_hours (
	id SERIAL NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	weekday INTEGER NOT NULL, 
	start_time TIME WITHOUT TIME ZONE NOT NULL, 
	end_time TIME WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_wh_weekday CHECK (weekday BETWEEN 0 AND 6), 
	CONSTRAINT ck_wh_order CHECK (end_time > start_time), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (id)
);

CREATE INDEX ix_working_hours_doctor_id ON working_hours (doctor_id);

CREATE TABLE bookings (
	id SERIAL NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	patient_id INTEGER NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	service_id INTEGER NOT NULL, 
	start_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	end_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	hold_expires_at TIMESTAMP WITHOUT TIME ZONE, 
	price_inr INTEGER NOT NULL, 
	source VARCHAR(20) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	confirmed_at TIMESTAMP WITHOUT TIME ZONE, 
	cancelled_at TIMESTAMP WITHOUT TIME ZONE, 
	cancel_reason VARCHAR(200), 
	reschedule_count INTEGER NOT NULL, 
	notes TEXT NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_booking_status CHECK (status IN ('held','confirmed','cancelled','completed','no_show','expired')), 
	CONSTRAINT ck_booking_order CHECK (end_at > start_at), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (id), 
	FOREIGN KEY(service_id) REFERENCES services (id)
);

CREATE INDEX ix_bookings_clinic_id ON bookings (clinic_id);

CREATE INDEX ix_bookings_clinic_start ON bookings (clinic_id, start_at);

CREATE INDEX ix_bookings_patient ON bookings (patient_id, status);

CREATE TABLE booking_events (
	id SERIAL NOT NULL, 
	booking_id INTEGER NOT NULL, 
	at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	event VARCHAR(30) NOT NULL, 
	actor VARCHAR(20) NOT NULL, 
	detail TEXT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id)
);

CREATE INDEX ix_booking_events_booking_id ON booking_events (booking_id);

CREATE TABLE calendar_events (
	booking_id INTEGER NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	calendar_id VARCHAR(255) NOT NULL, 
	event_id VARCHAR(64) NOT NULL, 
	synced VARCHAR(200) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	attempts INTEGER NOT NULL, 
	last_error TEXT NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (booking_id), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id)
);

CREATE INDEX ix_calendar_events_clinic_id ON calendar_events (clinic_id);

CREATE TABLE reminders (
	id SERIAL NOT NULL, 
	booking_id INTEGER NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	kind VARCHAR(8) NOT NULL, 
	for_start TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	due_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	attempts INTEGER NOT NULL, 
	claimed_at TIMESTAMP WITHOUT TIME ZONE, 
	sent_at TIMESTAMP WITHOUT TIME ZONE, 
	channel VARCHAR(12), 
	detail TEXT NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_reminder_once UNIQUE (booking_id, kind, for_start), 
	CONSTRAINT ck_reminder_status CHECK (status IN ('pending','sending','sent','skipped','failed')), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id)
);

CREATE INDEX ix_reminders_booking_id ON reminders (booking_id);

CREATE INDEX ix_reminders_due ON reminders (status, due_at);

CREATE TABLE slots (
	id SERIAL NOT NULL, 
	clinic_id VARCHAR(40) NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	start_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	end_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	booking_id INTEGER, 
	hold_expires_at TIMESTAMP WITHOUT TIME ZONE, 
	block_source VARCHAR(20), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_slot_doctor_start UNIQUE (doctor_id, start_at), 
	CONSTRAINT ck_slot_status CHECK (status IN ('free','held','booked','blocked')), 
	CONSTRAINT ck_slot_owner CHECK ((status IN ('held','booked') AND booking_id IS NOT NULL) OR (status IN ('free','blocked') AND booking_id IS NULL)), 
	CONSTRAINT ck_slot_hold CHECK (status = 'held' OR hold_expires_at IS NULL), 
	FOREIGN KEY(clinic_id) REFERENCES clinics (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (id), 
	FOREIGN KEY(booking_id) REFERENCES bookings (id)
);

CREATE INDEX ix_slots_booking_id ON slots (booking_id);

CREATE INDEX ix_slots_clinic_day ON slots (clinic_id, start_at, status);
