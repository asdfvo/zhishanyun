-- 智膳云 · MySQL 建表脚本
-- 由 SQLAlchemy 模型自动导出（backend/core/models.py），与应用建表逻辑完全一致。
-- 应用启动时也会自动 CREATE TABLE IF NOT EXISTS，此文件用于人工审阅或 DBA 部署。

CREATE DATABASE IF NOT EXISTS ai_nutritionist DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE ai_nutritionist;

CREATE TABLE users (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	username VARCHAR(50) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	gender VARCHAR(10), 
	age INTEGER, 
	height_cm FLOAT, 
	weight_kg FLOAT, 
	health_goals JSON, 
	created_at DATETIME NOT NULL DEFAULT now(), 
	updated_at DATETIME NOT NULL DEFAULT now(), 
	PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_users_username ON users (username);

CREATE TABLE chat_messages (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	session_id VARCHAR(64) NOT NULL, 
	`role` VARCHAR(20) NOT NULL, 
	content TEXT NOT NULL, 
	citations JSON, 
	created_at DATETIME NOT NULL DEFAULT now(), 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX ix_chat_messages_session_id ON chat_messages (session_id);
CREATE INDEX ix_chat_messages_user_id ON chat_messages (user_id);

CREATE TABLE health_reports (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	report_name VARCHAR(100) NOT NULL, 
	fasting_glucose FLOAT, 
	postprandial_glucose FLOAT, 
	total_cholesterol FLOAT, 
	triglycerides FLOAT, 
	hdl_cholesterol FLOAT, 
	ldl_cholesterol FLOAT, 
	systolic_bp INTEGER, 
	diastolic_bp INTEGER, 
	uric_acid FLOAT, 
	creatinine FLOAT, 
	bun FLOAT, 
	alt FLOAT, 
	ast FLOAT, 
	hemoglobin FLOAT, 
	notes TEXT, 
	created_at DATETIME NOT NULL DEFAULT now(), 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX ix_health_reports_user_id ON health_reports (user_id);

CREATE TABLE meal_plans (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	plan_name VARCHAR(100) NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	days JSON, 
	shopping_list JSON, 
	health_analysis JSON, 
	risk_level VARCHAR(20), 
	retry_count INTEGER NOT NULL, 
	agent_trace JSON, 
	rag_citations JSON, 
	model_used VARCHAR(80), 
	error_message TEXT, 
	created_at DATETIME NOT NULL DEFAULT now(), 
	updated_at DATETIME NOT NULL DEFAULT now(), 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX ix_meal_plans_user_id ON meal_plans (user_id);

CREATE TABLE taste_preferences (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	preferred_flavors JSON, 
	disliked_foods JSON, 
	preferred_cuisines JSON, 
	allergies JSON, 
	cooking_time_limit INTEGER, 
	difficulty_preference VARCHAR(20), 
	budget_level VARCHAR(20), 
	meal_count INTEGER, 
	updated_at DATETIME NOT NULL DEFAULT now(), 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX ix_taste_preferences_user_id ON taste_preferences (user_id);
