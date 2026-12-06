from locust import LoadTestShape
 
STAGES = [(180, 12), (360, 144), (600, 12), (780, 144), (1020, 12), (1200, 144), (1440, 12)]  # (end_second, users)
SPAWN_RATE = 50
 
 
class BurstShape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        for end, users in STAGES:
            if t < end:
                return users, SPAWN_RATE
        return None
