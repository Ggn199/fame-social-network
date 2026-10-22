from django.db.models import Q, Exists, OuterRef, When, IntegerField, FloatField, Count, ExpressionWrapper, Case, Value, F, Prefetch

from fame.models import Fame, FameLevels, FameUsers, ExpertiseAreas
from socialnetwork.models import Posts, SocialNetworkUsers


# general methods independent of html and REST views
# should be used by REST and html views


def _get_social_network_user(user) -> SocialNetworkUsers:
    """Given a FameUser, gets the social network user from the request. Assumes that the user is authenticated."""
    try:
        user = SocialNetworkUsers.objects.get(id=user.id)
    except SocialNetworkUsers.DoesNotExist:
        raise PermissionError("User does not exist")
    return user


def timeline(user: SocialNetworkUsers, start: int = 0, end: int = None, published=True, community_mode=False):
    """Get the timeline of the user. Assumes that the user is authenticated."""

    if community_mode:
        # Get IDs of communities the user has joined
        community_ids = list(user.communities.values_list('id', flat=True))
        
        # If user has no communities, return empty queryset
        if not community_ids:
            return Posts.objects.none()
        
        # Create a subquery to find valid communities for each post
        valid_community = ExpertiseAreas.objects.filter(
            id__in=community_ids,
            classified_as__pk=OuterRef('pk'),  # Correct relationship name
            community_members=user  # User is member of community
        ).filter(
            community_members=OuterRef('author')  # Author is member of same community
        )
        
        # Filter posts that have at least one valid community
        posts = Posts.objects.annotate(
            has_valid_community=Exists(valid_community)
        ).filter(
            (Q(published=True) | Q(author=user)),
            has_valid_community=True
        ).distinct().order_by('-submitted')
        # T4
        # in community mode, posts of communities are displayed if ALL of the following criteria are met:
        # 1. the author of the post is a member of the community
        # 2. the user is a member of the community
        # 3. the post contains the community’s expertise area
        # 4. the post is published or the user is the author

        
        #########################
        # add your code here
        #########################

    else:
        # in standard mode, posts of followed users are displayed
        _follows = user.follows.all()
        posts = Posts.objects.filter(
            (Q(author__in=_follows) & Q(published=published)) | Q(author=user)
        ).order_by("-submitted")
    if end is None:
        return posts[start:]
    else:
        return posts[start:end+1]


def search(keyword: str, start: int = 0, end: int = None, published=True):
    """Search for all posts in the system containing the keyword. Assumes that all posts are public"""
    posts = Posts.objects.filter(
        Q(content__icontains=keyword)
        | Q(author__email__icontains=keyword)
        | Q(author__first_name__icontains=keyword)
        | Q(author__last_name__icontains=keyword),
        published=published,
    ).order_by("-submitted")
    if end is None:
        return posts[start:]
    else:
        return posts[start:end+1]


def follows(user: SocialNetworkUsers, start: int = 0, end: int = None):
    """Get the users followed by this user. Assumes that the user is authenticated."""
    _follows = user.follows.all()
    if end is None:
        return _follows[start:]
    else:
        return _follows[start:end+1]


def followers(user: SocialNetworkUsers, start: int = 0, end: int = None):
    """Get the followers of this user. Assumes that the user is authenticated."""
    _followers = user.followed_by.all()
    if end is None:
        return _followers[start:]
    else:
        return _followers[start:end+1]


def follow(user: SocialNetworkUsers, user_to_follow: SocialNetworkUsers):
    """Follow a user. Assumes that the user is authenticated. If user already follows the user, signal that."""
    if user_to_follow in user.follows.all():
        return {"followed": False}
    user.follows.add(user_to_follow)
    user.save()
    return {"followed": True}


def unfollow(user: SocialNetworkUsers, user_to_unfollow: SocialNetworkUsers):
    """Unfollow a user. Assumes that the user is authenticated. If user does not follow the user anyway, signal that."""
    if user_to_unfollow not in user.follows.all():
        return {"unfollowed": False}
    user.follows.remove(user_to_unfollow)
    user.save()
    return {"unfollowed": True}


def submit_post(
    user: SocialNetworkUsers,
    content: str,
    cites: Posts = None,
    replies_to: Posts = None,
):
    """Submit a post for publication. Assumes that the user is authenticated.
    returns a tuple of three elements:
    1. a dictionary with the keys "published" and "id" (the id of the post)
    2. a list of dictionaries containing the expertise areas and their truth ratings
    3. a boolean indicating whether the user was banned and logged out and should be redirected to the login page
    """

    # create post  instance:
    post = Posts.objects.create(
        content=content,
        author=user,
        cites=cites,
        replies_to=replies_to,
    )

    # classify the content into expertise areas:
    # only publish the post if none of the expertise areas contains bullshit:
    _at_least_one_expertise_area_contains_bullshit, _expertise_areas = (
        post.determine_expertise_areas_and_truth_ratings()
    )
    post.published = not _at_least_one_expertise_area_contains_bullshit

    redirect_to_logout = False
 
 #  Check for negative expertise areas in user's fame profile
    user_negative_areas = Fame.objects.filter(
        user=user,
        fame_level__numeric_value__lt=0
    ).values_list('expertise_area__id', flat=True)

    for area_info in _expertise_areas:
        if area_info["expertise_area"].id in user_negative_areas:
            post.published = False
            break
    
    for area_info in _expertise_areas:
        if area_info["truth_rating"] and area_info["truth_rating"].numeric_value < 0:
            area = area_info["expertise_area"]
            try:
                user_reputation = Fame.objects.get(
                    user=user,
                    expertise_area=area
                )
                try:
                    lower_level = user_reputation.fame_level.get_next_lower_fame_level()
                    user_reputation.fame_level = lower_level
                    user_reputation.save()

                    if lower_level.numeric_value < 100 and area in user.communities.all():
                        user.communities.remove(area)


                except ValueError:
                    # User reached lowest level - ban them
                    user.is_active = False
                    user.save()
                    redirect_to_logout = True
                    Posts.objects.filter(author=user).update(published=False)
                    break
            except Fame.DoesNotExist:
                initial_negative_level = FameLevels.objects.get(name="Confuser")
                Fame.objects.create(
                    user=user,
                    expertise_area=area,
                    fame_level=initial_negative_level
                ) 
    

    post.save()

    return (
        {"published": post.published, "id": post.id},
        _expertise_areas,
        redirect_to_logout,
    )


def rate_post(
    user: SocialNetworkUsers, post: Posts, rating_type: str, rating_score: int
):
    """Rate a post. Assumes that the user is authenticated. If user already rated the post with the given rating_type,
    update that rating score."""
    user_rating = None
    try:
        user_rating = user.userratings_set.get(post=post, rating_type=rating_type)
    except user.userratings_set.model.DoesNotExist:
        pass

    if user == post.author:
        raise PermissionError(
            "User is the author of the post. You cannot rate your own post."
        )

    if user_rating is not None:
        # update the existing rating:
        user_rating.rating_score = rating_score
        user_rating.save()
        return {"rated": True, "type": "update"}
    else:
        # create a new rating:
        user.userratings_set.add(
            post,
            through_defaults={"rating_type": rating_type, "rating_score": rating_score},
        )
        user.save()
        return {"rated": True, "type": "new"}


def fame(user: SocialNetworkUsers):
    """Get the fame of a user. Assumes that the user is authenticated."""
    try:
        user = SocialNetworkUsers.objects.get(id=user.id)
    except SocialNetworkUsers.DoesNotExist:
        raise ValueError("User does not exist")

    return user, Fame.objects.filter(user=user)


def bullshitters():
    """Return a dictionary mapping expertise areas to lists of users with negative fame in those areas."""
    bullshitters_dict = {}

    # Get all expertise areas with at least one negative fame entry
    negative_areas = ExpertiseAreas.objects.filter(
        fame__fame_level__numeric_value__lt=0
    ).distinct()

    for area in negative_areas:
        # Get users with negative fame in this area, sorted by worst fame first
        users_with_negative_fame = Fame.objects.filter(
            expertise_area=area,
            fame_level__numeric_value__lt=0
        ).select_related('user', 'fame_level').order_by(
            'fame_level__numeric_value',
            '-user__date_joined'
        )

        user_list = []
        for fame_entry in users_with_negative_fame:
            user_list.append({
                "user": fame_entry.user,
                "fame_level_numeric": fame_entry.fame_level.numeric_value,
                "fame_level_name": fame_entry.fame_level.name,  # ✅ Added
                "date_joined": fame_entry.user.date_joined
            })

        if user_list:
            bullshitters_dict[area] = user_list

    return bullshitters_dict

   

def join_community(user: SocialNetworkUsers, community: ExpertiseAreas):
    """Join a specified community. Note that this method does not check whether the user is eligible for joining the
    community.
    """
    qualifies = Fame.objects.filter(
        user=user,
        expertise_area=community,
        fame_level__numeric_value__gte=100  # Assuming "Super Pro" = 100
    ).exists()

    if qualifies:
        user.communities.add(community)
        
    pass



def leave_community(user: SocialNetworkUsers, community: ExpertiseAreas):
    """Leave a specified community."""
    if user.communities.filter(id=community.id).exists():
        user.communities.remove(community)

    

def similar_users(user: SocialNetworkUsers):
    """Compute the similarity of user with all other users. The method returns a QuerySet of FameUsers annotated
    with an additional field 'similarity'. Sort the result in descending order according to 'similarity', in case
    there is a tie, within that tie sort by date_joined (most recent first)"""

    
   
    # Get current user's fame profile {expertise_area_id: numeric_value}
    user_fame = {
        fame.expertise_area_id: fame.fame_level.numeric_value
        for fame in Fame.objects.filter(user=user).select_related('fame_level')
    }
    
    if not user_fame:
        return SocialNetworkUsers.objects.none()
    
    # Get all other users with their fame profiles
    other_users = SocialNetworkUsers.objects.exclude(id=user.id).prefetch_related(
        Prefetch('fame_set', queryset=Fame.objects.select_related('fame_level'))
    )
    
    # Calculate similarity for each user
    results = []
    for other_user in other_users:
        match_count = 0
        
        # Check each of the current user's expertise areas
        for area_id, user_score in user_fame.items():
            # Find other user's fame in this area
            other_fame = next(
                (f for f in other_user.fame_set.all() if f.expertise_area_id == area_id),
                None
            )
            
            if other_fame:
                # Check if scores are within 100 points
                if abs(user_score - other_fame.fame_level.numeric_value) <= 100:
                    match_count += 1
        
        # Calculate similarity score
        if match_count > 0:
            similarity = match_count / len(user_fame)
            results.append({
                'user': other_user,
                'similarity': similarity,
                'date_joined': other_user.date_joined
            })
    
    # Sort by similarity (descending) and date_joined (descending)
    results.sort(key=lambda x: (-x['similarity'], -x['date_joined'].timestamp()))
    
    # Create a QuerySet with annotated similarity (for compatibility)
    user_ids = [r['user'].id for r in results]
    return SocialNetworkUsers.objects.filter(id__in=user_ids).annotate(
        similarity=Case(
            *[When(id=uid, then=Value(sim)) 
              for uid, sim in zip(user_ids, [r['similarity'] for r in results])],
            default=Value(0),
            output_field=FloatField()
        )
    ).order_by('-similarity', '-date_joined')
    
    
   
