CREATE ROLE {role_name} LOGIN PASSWORD '<set-password>';

GRANT CONNECT ON DATABASE {database_name} TO {role_name};
GRANT USAGE ON SCHEMA public TO {role_name};
GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role_name};
ALTER DEFAULT PRIVILEGES IN SCHEMA public
GRANT SELECT ON TABLES TO {role_name};
