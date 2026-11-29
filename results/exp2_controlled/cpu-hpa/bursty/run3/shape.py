from locust import LoadTestShape
 
STAGES = [(180, 1), (240, 8), (420, 1), (480, 8), (660, 1), (720, 8), (900, 1)]  # (end_second, users)
SPAWN_RATE = 50
 
 
class BurstShape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        for end, users in STAGES:
            if t < end:
                return users, SPAWN_RATE
        return None
