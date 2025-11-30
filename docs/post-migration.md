After doing a export and re-import all the sequences were broken. This fixed.

```sql
DO $$
DECLARE
    table_rec RECORD;
    max_id INTEGER;
    seq_name TEXT;
BEGIN
    -- Loop through tables with INTEGER/BIGINT id columns only
    FOR table_rec IN 
        SELECT table_name
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND column_name = 'id'
          AND is_nullable = 'NO'
          AND data_type IN ('integer', 'bigint')
          AND column_default IS NULL
          AND is_identity = 'NO'  -- Skip identity columns
    LOOP
        seq_name := table_rec.table_name || '_id_seq';
        
        -- Get max ID from table
        EXECUTE format('SELECT COALESCE(MAX(id), 0) FROM %I', table_rec.table_name) INTO max_id;
        
        -- Create sequence if it doesn't exist
        EXECUTE format('CREATE SEQUENCE IF NOT EXISTS %I START WITH %s', seq_name, max_id + 1);
        
        -- Set sequence to correct value
        EXECUTE format('SELECT setval(%L, %s, false)', seq_name, max_id + 1);
        
        -- Link sequence to column
        EXECUTE format('ALTER TABLE %I ALTER COLUMN id SET DEFAULT nextval(%L)', table_rec.table_name, seq_name);
        
        -- Set sequence ownership
        EXECUTE format('ALTER SEQUENCE %I OWNED BY %I.id', seq_name, table_rec.table_name);
        
        RAISE NOTICE 'Fixed sequence for table: %', table_rec.table_name;
    END LOOP;
END $$;

```

Similar issue: https://medium.com/workindia-in/fixing-django-migrations-after-an-aws-dms-database-migration-f805aa31dd32
